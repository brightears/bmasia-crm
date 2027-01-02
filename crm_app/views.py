from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny, IsAdminUser
from rest_framework.parsers import MultiPartParser, FormParser
from crm_app.read_only_role import CrmJWTAuthentication, CrmSessionAuthentication, CrmTokenAuthentication
from django_filters.rest_framework import DjangoFilterBackend
from django.db.models import Q, Sum, Count, Avg
from django.utils import timezone
from datetime import datetime, timedelta
from calendar import monthrange
from django.contrib.auth import login, logout
from django.contrib.auth.hashers import check_password
from rest_framework.authtoken.models import Token
from rest_framework_simplejwt.tokens import RefreshToken
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import get_user_model
import csv
import json
import logging
from django.core.serializers.json import DjangoJSONEncoder
import os
import re
import uuid
from decimal import Decimal
from crm_app.opportunity_filters import OpportunityFilter
from crm_app.services.document_context import customer_legal_entity_name, effective_billing_entity
from crm_app.services.document_entity_filters import filter_document_entity
from crm_app.services.recipients import NoRecipient, contact_stopped_reply, no_recipient_response
from crm_app.dates import business_today
from crm_app.currency_format import currency_prefix
from crm_app.contract_pdf_v2 import (
    clause_addition_markup, fill_template_values, literal_hyphens, optional_clause_paragraph, paragraph_text,
    split_clause_placements, stored_markup,
)

logger = logging.getLogger(__name__)

DEFAULT_BMASIA_CONTACT_NAME = 'Norbert Platzer'
DEFAULT_BMASIA_CONTACT_TITLE = 'Director of Operations'

# Production ContractTemplate primary key for the maintained Hilton HPA. Keep
# the exact-name aliases for fixtures and newly seeded environments, but do not
# let a cosmetic CRM rename turn off the Hilton signing-copy safety policy.
HILTON_FULL_TEMPLATE_IDS = frozenset({'12', '19'})
HILTON_FULL_TEMPLATE_NAMES = frozenset({
    'hilton international',
    'hilton international — stream-only',
    'hilton participation agreement',
    'hilton hpa',
})

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

# Register Unicode-capable fonts (DejaVu ships with ReportLab)
pdfmetrics.registerFont(TTFont('DejaVuSans', 'DejaVuSans.ttf'))
pdfmetrics.registerFont(TTFont('DejaVuSans-Bold', 'DejaVuSans-Bold.ttf'))


def _unicode_base_fonts(styles):
    """Point ReportLab's built-in base styles at the registered DejaVu fonts, so any Paragraph that
    inherits 'Normal'/'BodyText'/heading styles (preamble, party names, clauses, notes — including
    Vietnamese diacritics like Ệ Ư Ớ) renders real glyphs instead of Helvetica tofu. Only the
    Helvetica family is remapped; Courier/Times are left alone. Returns the same stylesheet."""
    _map = {'Helvetica': 'DejaVuSans', 'Helvetica-Bold': 'DejaVuSans-Bold',
            'Helvetica-Oblique': 'DejaVuSans', 'Helvetica-BoldOblique': 'DejaVuSans-Bold'}
    for _name in list(styles.byName):
        s = styles[_name]
        if getattr(s, 'fontName', None) in _map:
            s.fontName = _map[s.fontName]
    return styles

from .models import (
    User, Company, Contact, Note, Task, AuditLog, start_of_local_day,
    Opportunity, OpportunityActivity, Contract, Invoice, InvoiceLineItem, ContractZone,
    Quote, QuoteLineItem, QuoteAttachment, QuoteActivity,
    EmailTemplate, EmailSequence, SequenceStep, SequenceEnrollment, SequenceStepExecution,
    CustomerSegment, EmailCampaign, CampaignRecipient,
    Ticket, TicketComment, TicketAttachment,
    KBCategory, KBTag, KBArticle, KBArticleView, KBArticleRating,
    KBArticleRelation, KBArticleAttachment, TicketKBArticle,
    Zone, Device, ClientTechDetail, StaticDocument, DocumentSequence,
    ContractTemplate, ServicePackageItem, CorporatePdfTemplate, ContractDocument,
    SeasonalTriggerDate,
    MonthlyRevenueSnapshot, MonthlyRevenueTarget, ContractRevenueEvent,
    Vendor, ExpenseCategory, RecurringExpense, ExpenseEntry,
    EmailLog,
    ProspectSequence, ProspectSequenceStep, ProspectEnrollment, ProspectStepExecution,
    ProspectReply, AIEmailDraft,
    RevenueRecognitionSchedule, RevenueRecognitionEntry,
    LeadResearchRun, ResearchLead,
)
from .serializers import (
    UserSerializer, CompanySerializer, ContactSerializer, NoteSerializer,
    TaskSerializer, OpportunitySerializer, OpportunityActivitySerializer,
    ContractSerializer, ContractZoneSerializer, InvoiceSerializer, AuditLogSerializer,
    LoginSerializer, DashboardStatsSerializer, BulkOperationSerializer,
    QuoteSerializer, QuoteLineItemSerializer, QuoteAttachmentSerializer, QuoteActivitySerializer,
    EmailTemplateSerializer, EmailSequenceSerializer, SequenceStepSerializer,
    SequenceEnrollmentSerializer, SequenceStepExecutionSerializer,
    CustomerSegmentSerializer, TicketSerializer, TicketCommentSerializer, TicketAttachmentSerializer,
    KBCategorySerializer, KBTagSerializer, KBArticleSerializer, KBArticleListSerializer,
    KBArticleViewSerializer, KBArticleRatingSerializer, KBArticleRelationSerializer,
    KBArticleAttachmentSerializer, TicketKBArticleSerializer,
    ZoneSerializer, DeviceSerializer, ClientTechDetailSerializer, StaticDocumentSerializer,
    ContractTemplateSerializer, ServicePackageItemSerializer, CorporatePdfTemplateSerializer, ContractDocumentSerializer,
    SeasonalTriggerDateSerializer,
    MonthlyRevenueSnapshotSerializer, MonthlyRevenueTargetSerializer, ContractRevenueEventSerializer, RevenueMonthlyDataSerializer,
    VendorSerializer, ExpenseCategorySerializer, RecurringExpenseSerializer, ExpenseEntrySerializer, ExpenseEntryCreateSerializer,
    EmailLogSerializer,
    ProspectSequenceSerializer, ProspectSequenceStepSerializer, ProspectEnrollmentSerializer,
    ProspectStepExecutionSerializer, ProspectReplySerializer, AIEmailDraftSerializer,
    ResearchLeadSerializer, LeadResearchRunSerializer,
)
from .password_rules import password_problem
from .services.ai_draft_sending import (
    MAY_HAVE_BEEN_SENT, WatchedConnection, claim_review, claim_sending, close_step, offer_again,
)
from .services.delete_guards import GuardedDestroyMixin
from .request_policy import (
    AdminOnWebsite, FinanceOrAdminOnWebsite, PersonForConfigurationWrites, SalesOrAdminOnWebsite,
    StaffOrAdminOnWebsite, StaffOrTechOnWebsite, WritesOnWebsite,
)
from .api_errors import (
    client_error_text, error_response, internal_error_text, mail_failure_text, safe_mail_message, smtp_error_text,
)
from .permissions import (
    RoleBasedPermission, DepartmentPermission, CompanyAccessPermission,
    TaskAssigneePermission, ReadOnlyForNonOwner,
    CommercialDocumentPreviewPermission, PersonSignedInToWebsite, IsSalesOrAdmin,
)
from .rene_auth import (
    IsReneRenewalReaderOrAuthenticatedUser,
    ReneRenewalBearerAuthentication,
)
from .permissions import IsFinanceOrAdmin


def serialize_audit_changes(obj):
    """Make nested audit values safe for JSONField, including dates and UUIDs."""
    return json.loads(json.dumps(obj, cls=DjangoJSONEncoder))


REDACTED_AUDIT_VALUE = '[redacted]'


def redact_secret_changes(changes):
    """Replace the values of secret-like keys in an audit ``changes`` dict, at any depth.

    The REST serializers already leave such fields out of their output; this keeps an
    audit row free of them if a serializer ever includes one. See
    crm_app/services/audit_redaction.py.
    """
    from crm_app.services.audit_redaction import redact_changes
    return redact_changes(changes)


def _format_duration(start_date, end_date):
    """Format a whole-month inclusive term; partial months use dates only."""
    if not start_date or not end_date:
        return 'As specified'
    exclusive_end = end_date + timedelta(days=1)
    months = ((exclusive_end.year - start_date.year) * 12 +
              (exclusive_end.month - start_date.month))
    target_index = start_date.year * 12 + start_date.month - 1 + months
    target_year, target_month_index = divmod(target_index, 12)
    target_month = target_month_index + 1
    anniversary = start_date.replace(
        year=target_year,
        month=target_month,
        day=min(start_date.day, monthrange(target_year, target_month)[1]),
    )
    if anniversary != exclusive_end:
        return ''
    if months <= 0:
        return '0 months'
    if months == 1:
        return '1 month'
    if months < 12:
        return f'{months} months'
    if months == 12:
        return '1 year'
    if months % 12 == 0:
        years = months // 12
        return f'{years} year{"s" if years > 1 else ""}'
    years = months // 12
    remaining = months % 12
    return f'{years} year{"s" if years > 1 else ""} and {remaining} month{"s" if remaining > 1 else ""}'


def _duration_months(start_date, end_date):
    if not start_date or not end_date:
        return 0
    months = ((end_date.year - start_date.year) * 12 +
              (end_date.month - start_date.month))
    if end_date.day > start_date.day:
        months += 1
    return months


def _manager_count(manager):
    try:
        return manager.count()
    except TypeError:
        return len(manager)
    except AttributeError:
        return 0


ENDED_TERM_STATUSES = ('Renewed', 'Cancelled', 'Expired')


def _uses_term_zones(contract):
    return getattr(contract, 'status', None) in ENDED_TERM_STATUSES and hasattr(contract, 'get_term_zones')


# "{{soundtrack_price_per_zone}}" / "{{beatbreeze_price_per_zone}}", with an
# optional "|fallback" (see ContractViewSet._fill_service_price_tokens).
SERVICE_PRICE_TOKEN = re.compile(
    r'\{\{\s*(soundtrack|beatbreeze)_price_per_zone\s*(?:\|([^{}]*))?\}\}'
)


def _document_zones(contract):
    """Zones a document shows when the contract has no service-location rows.

    A term that has ended (Renewed, Cancelled, Expired) shows the zones linked
    during its term (Contract.get_term_zones), so a Renewed term whose links were
    handed over, or a Cancelled term, still lists what it covered. A live
    contract shows the links open today, as before."""
    if _uses_term_zones(contract):
        return contract.get_term_zones()
    getter = getattr(contract, 'get_active_zones', None)
    return getter() if getter else Zone.objects.none()


def _document_zone_count(contract):
    if _uses_term_zones(contract):
        return int(contract.get_term_zone_count())
    getter = getattr(contract, 'get_zone_count', None)
    return int(getter()) if getter else 0


def _contract_zone_count(contract):
    service_locations = getattr(contract, 'service_locations', None)
    service_location_count = _manager_count(service_locations)
    if service_location_count:
        return service_location_count
    return _document_zone_count(contract)


def _contract_line_items_cover_full_term(contract, duration_months, line_items=None):
    """Detect line-item contracts whose quantity already includes the multi-year term."""
    if duration_months <= 12:
        return False

    if _is_one_time_billing(contract):
        return True

    if line_items is None:
        line_item_manager = getattr(contract, 'line_items', None)
        if not line_item_manager:
            return False
        line_items = list(line_item_manager.all())
    if not line_items:
        return False

    zone_count = _contract_zone_count(contract)
    if zone_count <= 0:
        return False

    years = Decimal(str(duration_months)) / Decimal('12')
    expected_quantity = Decimal(str(zone_count)) * years
    actual_quantity = sum(
        Decimal(str(getattr(item, 'quantity', 0) or 0))
        for item in line_items
    )
    return abs(actual_quantity - expected_quantity) <= Decimal('0.01')


def _contract_total_contract_value(total_with_tax, duration_months, contract, line_items=None):
    if duration_months <= 12:
        return total_with_tax
    if _contract_line_items_cover_full_term(contract, duration_months, line_items):
        return total_with_tax
    return total_with_tax * (duration_months / 12)


def _is_one_time_billing(contract):
    billing_frequency = (getattr(contract, 'billing_frequency', '') or '').strip().lower()
    return billing_frequency in {'one-time', 'one time', 'onetime', 'upfront', 'full term', 'full-term'}


def _contract_invoice_frequency_text(contract):
    return 'once' if _is_one_time_billing(contract) else (getattr(contract, 'billing_frequency', '') or 'annually').lower()


def _contract_fee_period_suffix(contract):
    return '' if _is_one_time_billing(contract) else ' per year'


def _contract_fee_kind_text(contract):
    return 'one-time fee' if _is_one_time_billing(contract) else 'annual fee'


def _format_duration_from_months(months):
    """Format a month count as human-readable text for Quote PDFs."""
    if not months or months <= 0:
        return 'As specified'
    if months == 1:
        return '1 month'
    if months < 12:
        return f'{months} months'
    if months == 12:
        return '1 year'
    if months % 12 == 0:
        years = months // 12
        return f'{years} year{"s" if years > 1 else ""}'
    years = months // 12
    remaining = months % 12
    return f'{years} year{"s" if years > 1 else ""} and {remaining} month{"s" if remaining > 1 else ""}'


def format_address_multiline(company):
    """Format company address as multi-line HTML for PDF BILL TO sections.
    Builds line-by-line from individual fields to avoid splitting commas within values.
    Filters out 'Other' country (dropdown catch-all value).
    Deduplicates: skips city/state/postal/country if already in address lines."""
    return '<br/>'.join(_address_lines(company))


def paragraph_address_multiline(company):
    """format_address_multiline with every stored line escaped for Paragraph markup."""
    return '<br/>'.join(paragraph_text(line) for line in _address_lines(company))


def paragraph_lines(value):
    """Escape multi-line stored plain text for Paragraph markup, one line per <br/>."""
    return '<br/>'.join(paragraph_text(line) for line in str(value or '').split('\n'))


def _address_lines(company):
    if not company:
        return []
    lines = []
    addr_text = ' '.join(filter(None, [company.address_line1, company.address_line2])).lower()
    if company.address_line1:
        lines.append(company.address_line1)
    if company.address_line2:
        lines.append(company.address_line2)
    if company.city and company.city.lower() not in addr_text:
        lines.append(company.city)
    if company.state and company.state.lower() not in addr_text:
        lines.append(company.state)
    if company.postal_code and company.postal_code not in addr_text:
        lines.append(company.postal_code)
    if company.country and company.country != 'Other' and company.country.lower() not in addr_text:
        lines.append(company.country)
    return lines


class BaseModelViewSet(viewsets.ModelViewSet):
    """Base viewset with common functionality"""
    permission_classes = [IsAuthenticated]  # Hardened 09.05.2026 — Cira gatekeeper era
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    
    def get_queryset(self):
        """Override to apply role-based filtering"""
        queryset = super().get_queryset()
        user = self.request.user
        
        # For development: if no authenticated user, return all
        if not user.is_authenticated:
            return queryset
        
        # Admin sees everything
        if user.role == 'Admin':
            return queryset
        
        # Apply role-based filtering
        # TEMPORARILY DISABLED for development - all authenticated users see all data
        # TODO: Re-enable role-based filtering in production
        # if user.role == 'Sales':
        #     # Sales sees companies they have opportunities for
        #     if self.basename == 'company':
        #         company_ids = Opportunity.objects.filter(owner=user).values_list('company_id', flat=True)
        #         return queryset.filter(Q(id__in=company_ids) | Q(opportunities__owner=user)).distinct()

        return queryset
    
    def perform_create(self, serializer):
        """Add audit logging on create"""
        instance = serializer.save()
        self.log_action('CREATE', instance)
    
    @transaction.atomic
    def perform_update(self, serializer):
        """Add audit logging on update"""
        old_instance = self.get_object()
        old_data = self.get_serializer(old_instance).data

        instance = serializer.save()
        new_data = self.get_serializer(instance).data

        changes = {}
        for key, new_value in new_data.items():
            old_value = old_data.get(key)
            if old_value != new_value:
                changes[key] = {'old': old_value, 'new': new_value}

        # The snapshot can contain date/Decimal values as well as UUIDs.
        changes = redact_secret_changes(serialize_audit_changes(changes))
        self.log_action('UPDATE', instance, changes)
    
    def destroy(self, request, *args, **kwargs):
        """DELETE /{id}/ under the rules in crm_app/services/delete_guards.py (409/403 when refused)."""
        from crm_app.services.delete_guards import destroy_one
        deleted, refusal, http_status = destroy_one(self, self.get_object())
        if not deleted:
            return Response(refusal, status=http_status)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @transaction.atomic
    def perform_destroy(self, instance):
        """Add audit logging on delete (one transaction: a refused delete leaves no audit row)"""
        self.log_action('DELETE', instance)
        instance.delete()
    
    def log_action(self, action, instance, changes=None):
        """Create audit log entry"""
        request = self.request
        raw_request = getattr(request, '_request', request)
        if action == 'VIEW' and getattr(raw_request, '_bmasia_suppress_pdf_activity', False):
            return
        if not request.user.is_authenticated:
            return  # Skip for internal/anonymous requests (e.g. PDF via RequestFactory)
        AuditLog.objects.create(
            user=request.user,
            action=action,
            model_name=instance.__class__.__name__,
            record_id=str(instance.pk),
            ip_address=self.get_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', ''),
            changes=changes,
            additional_data={
                'timestamp': timezone.now().isoformat(),
                'view': self.__class__.__name__
            }
        )
    
    def get_client_ip(self, request):
        """Get client IP address"""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip
    
    # Bulk operations this record type offers (crm_app/services/bulk_updates.py). None by default;
    # each operation follows the same rules as the single edit or delete, record by record.
    bulk_allowed = frozenset()

    @action(detail=False, methods=['post'])
    def bulk_operations(self, request):
        """Bulk operations enabled for this record type (bulk_allowed), one record at a time."""
        from crm_app.services.bulk_updates import run_bulk_operation
        return run_bulk_operation(self, request)
    
    def export_csv(self, queryset):
        """Export queryset to CSV"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{self.basename}_export.csv"'
        
        writer = csv.writer(response)
        
        # Get field names from serializer
        serializer = self.get_serializer(queryset.first())
        headers = list(serializer.data.keys())
        writer.writerow(headers)
        
        # Write data rows
        for obj in queryset:
            serializer = self.get_serializer(obj)
            row = [str(value) for value in serializer.data.values()]
            writer.writerow(row)
        
        return response


class UserViewSet(BaseModelViewSet):
    """
    ViewSet for User management.
    - List/Create/Update/Delete: Admin only
    - Profile actions: Authenticated user (self only)
    """
    queryset = User.objects.all().order_by('-date_joined')
    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['role', 'is_active', 'department']
    search_fields = ['username', 'email', 'first_name', 'last_name']
    ordering_fields = ['username', 'email', 'role', 'date_joined', 'last_login']
    ordering = ['-date_joined']

    # Reads, and the actions that act only on the caller's own account. Every
    # other action, inherited ones included, changes who may sign in, with which
    # password or role: staff and a person signed in to the website only.
    # crm_app/tests/test_user_admin_routes.py fails when an action is added
    # without being listed here or guarded.
    OPEN_READ_ACTIONS = frozenset({'list', 'retrieve'})
    SELF_SERVICE_ACTIONS = frozenset({'me', 'change_password', 'update_smtp', 'test_smtp', 'upload_avatar', 'mail_sender'})

    def get_permissions(self):
        if self.action in self.OPEN_READ_ACTIONS or self.action in self.SELF_SERVICE_ACTIONS:
            return [IsAuthenticated()]
        return [IsAdminUser(), PersonSignedInToWebsite()]

    @action(detail=False, methods=['post'])
    def bulk_operations(self, request):
        """Not available for users: accounts are changed one at a time."""
        return Response({'error': 'Users are changed one at a time on the Users page; '
                                  'bulk changes to users are not available.'},
                        status=status.HTTP_405_METHOD_NOT_ALLOWED)

    @action(detail=False, methods=['get', 'patch'])
    def me(self, request):
        """Get or update current user's profile"""
        if request.method == 'GET':
            serializer = self.get_serializer(request.user)
            return Response(serializer.data)

        # PATCH - update own profile (but not role)
        data = request.data.copy()
        data.pop('role', None)  # Users cannot change their own role
        data.pop('is_active', None)  # Users cannot deactivate themselves
        # The username is read-only here; an administrator changes it.
        if data.get('username') not in (None, request.user.username):
            return Response({'username': ['The username cannot be changed here.']},
                            status=status.HTTP_400_BAD_REQUEST)
        data.pop('username', None)
        # A new password needs the current one, as in change_password.
        # .get, not .pop: on a multipart body QueryDict.pop returns a list.
        current_password = request.data.get('current_password')
        data.pop('current_password', None)
        if data.get('password') and not (
                current_password and request.user.check_password(current_password)):
            return Response({'current_password': ['Enter your current password to set a new one.']},
                            status=status.HTTP_400_BAD_REQUEST)
        serializer = self.get_serializer(request.user, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    @action(detail=False, methods=['post'])
    def change_password(self, request):
        """Change current user's password"""
        user = request.user
        old_password = request.data.get('old_password')
        new_password = request.data.get('new_password')

        if not old_password or not new_password:
            return Response(
                {'error': 'Both old_password and new_password are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not check_password(old_password, user.password):
            return Response(
                {'error': 'Current password is incorrect'},
                status=status.HTTP_400_BAD_REQUEST
            )

        problem = password_problem(new_password, user)
        if problem:
            # 'error' is what the profile page shows; the field name is for other callers.
            return Response({'error': problem, 'new_password': [problem]}, status=status.HTTP_400_BAD_REQUEST)

        user.set_password(new_password)
        user.save()
        return Response({'message': 'Password changed successfully'})

    @action(detail=False, methods=['post'])
    def update_smtp(self, request):
        """Update current user's SMTP settings"""
        user = request.user
        smtp_email = request.data.get('smtp_email')
        smtp_password = request.data.get('smtp_password')

        # Allow clearing SMTP settings
        if smtp_email == '' and smtp_password == '':
            user.smtp_email = None
            user.smtp_password = None
            user.save()
            return Response({
                'message': 'SMTP settings cleared',
                'smtp_configured': False
            })

        if smtp_email:
            user.smtp_email = smtp_email
        if smtp_password:
            user.smtp_password = smtp_password
        user.save()

        return Response({
            'message': 'SMTP settings updated',
            'smtp_email': user.smtp_email,
            'smtp_configured': bool(user.smtp_email and user.smtp_password)
        })

    @action(detail=False, methods=['get'])
    def mail_sender(self, request):
        """The From address the caller's quotes, contracts, invoices and receipts are sent with."""
        from crm_app.services.email_service import document_sender
        from_email, own_mailbox = document_sender(request.user)
        return Response({'from_email': from_email, 'own_mailbox': own_mailbox})

    @action(detail=False, methods=['post'])
    def test_smtp(self, request):
        """Test current user's SMTP configuration by sending a test email"""
        user = request.user
        if not user.smtp_email or not user.smtp_password:
            return Response(
                {'error': 'SMTP not configured'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            import smtplib

            # Test SMTP connection
            smtp = smtplib.SMTP('smtp.gmail.com', 587)
            smtp.starttls()
            smtp.login(user.smtp_email, user.smtp_password)
            smtp.quit()

            return Response({
                'success': True,
                'message': 'SMTP connection successful'
            })
        except Exception as e:
            return Response(
                {'success': False, 'error': smtp_error_text(request, e)},
                status=status.HTTP_400_BAD_REQUEST
            )

    @action(detail=True, methods=['post'])
    def test_smtp_send(self, request, pk=None):
        """Admin: Test a specific user's SMTP by sending actual email"""
        if not request.user.role == 'Admin':
            return Response({'error': 'Admin only'}, status=status.HTTP_403_FORBIDDEN)

        user = self.get_object()
        to_email = request.data.get('to_email', request.user.email)

        if not user.smtp_email or not user.smtp_password:
            return Response({'error': f'{user.username} SMTP not configured'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            import smtplib
            from email.mime.text import MIMEText

            smtp = smtplib.SMTP('smtp.gmail.com', 587)
            smtp.starttls()
            smtp.login(user.smtp_email, user.smtp_password)

            msg = MIMEText(f"Test email from {user.smtp_email} - SMTP verification successful!")
            msg['Subject'] = f'[TEST] {user.username} SMTP Verification'
            msg['From'] = user.smtp_email
            msg['To'] = to_email

            smtp.send_message(msg)
            smtp.quit()

            return Response({
                'success': True,
                'message': f'Test email sent from {user.smtp_email} to {to_email}'
            })
        except Exception as e:
            return Response({'success': False, 'error': smtp_error_text(request, e)}, status=status.HTTP_400_BAD_REQUEST)


    @action(detail=False, methods=["post"], url_path="upload-avatar",
           parser_classes=[MultiPartParser, FormParser])
    def upload_avatar(self, request):
        """Upload and save avatar as base64 data URL"""
        import base64
        from PIL import Image as PILImage
        from io import BytesIO

        if "avatar" not in request.FILES:
            return Response({"error": "No avatar file provided"}, status=400)

        avatar_file = request.FILES["avatar"]

        # Validate file type
        allowed_types = ["image/jpeg", "image/png", "image/gif", "image/webp"]
        if avatar_file.content_type not in allowed_types:
            return Response(
                {"error": "Invalid file type. Use JPEG, PNG, GIF, or WebP."},
                status=400,
            )

        # Resize and convert to base64
        try:
            img = PILImage.open(avatar_file)
            img = img.convert("RGB")
            img.thumbnail((150, 150), PILImage.LANCZOS)

            buffer = BytesIO()
            img.save(buffer, format="JPEG", quality=85)
            buffer.seek(0)

            base64_data = base64.b64encode(buffer.read()).decode("utf-8")
            data_url = f"data:image/jpeg;base64,{base64_data}"

            request.user.avatar_url = data_url
            request.user.save(update_fields=["avatar_url"])

            return Response({"avatar_url": data_url})
        except Exception as e:
            return Response(
                {"error": internal_error_text(request, e, "The file could not be read as an image")}, status=400
            )

class CompanyViewSet(BaseModelViewSet):
    """ViewSet for Company management with enhanced features"""
    queryset = Company.objects.all().prefetch_related(
        'contacts',
        'zones',
        'opportunities',
        'contracts'
    )
    serializer_class = CompanySerializer
    search_fields = ['name', 'website', 'notes', 'country']
    ordering_fields = ['name', 'created_at', 'updated_at', 'industry', 'country']
    ordering = ['name']
    # Inherits permission_classes = [IsAuthenticated] from BaseModelViewSet
    filterset_fields = ['industry', 'is_active', 'country', 'is_corporate_parent', 'parent_company']

    def get_queryset(self):
        """Override to dynamically optimize queryset based on action"""
        queryset = super().get_queryset()

        # For list action, optimize for serialization
        if self.action == 'list':
            # Everything CompanySerializer reads, fetched once per page (no per-row queries).
            from crm_app.services.list_querysets import company_list_queryset
            from beat_breeze_link.signups import with_signups
            queryset = with_signups(company_list_queryset(queryset))
        elif self.action == 'retrieve':
            # For detail view, include even more related data
            queryset = queryset.select_related('parent_company').prefetch_related(
                'contacts',
                'zones',
                'opportunities',
                'opportunities__activities',
                'contracts',
                'contracts__invoices',
                'tasks',
                'child_companies'
            )

        return queryset

    # list(): errors are answered by crm_app.api_errors.api_exception_handler (generic message
    # and a request id; an invalid page is a 404 again instead of a 500).

    @action(detail=False, methods=['get'], url_path='simple')
    def simple_list(self, request):
        """Lightweight company list for dropdowns — returns only id, name, country, billing_entity."""
        companies = Company.objects.values('id', 'name', 'country', 'billing_entity').order_by('name')

        # Optional filter
        billing_entity = request.query_params.get('billing_entity')
        if billing_entity:
            companies = companies.filter(billing_entity=billing_entity)

        search = request.query_params.get('search')
        if search:
            companies = companies.filter(name__icontains=search)

        return Response(list(companies))

    @action(detail=True, methods=['get'], url_path='care-touches')
    def care_touches(self, request, pk=None):
        """Read-only: the 20 most recent client-care touches for this company.

        Touches are written only through the Cara bearer endpoint; the website
        never creates, edits or deletes them.
        """
        from crm_app.services.care_touches import recent_touches
        company = self.get_object()
        return Response(recent_touches(company.pk, limit=20))

    @action(detail=True, methods=['get'])
    def dashboard(self, request, pk=None):
        """Get company dashboard data"""
        company = self.get_object()
        
        # Get related statistics
        opportunities = company.opportunities.open()
        open_values = opportunities.value_by_currency()
        contracts = company.contracts.filter(Contract.counts_as_active())
        tasks = company.tasks.all()
        
        dashboard_data = {
            'company': self.get_serializer(company).data,
            'stats': {
                'opportunities_count': opportunities.count(),
                'opportunities_value': _single_total(open_values),
                'opportunities_value_by_currency': open_values,
                'contracts_count': contracts.count(),
                'contracts_value': contracts.aggregate(Sum('value'))['value__sum'] or 0,
                'open_tasks': tasks.open().count(),
                'overdue_tasks': tasks.overdue().count(),
            },
            'recent_activities': self.get_recent_activities(company),
            'upcoming_tasks': self.get_upcoming_tasks(company),
        }
        
        return Response(dashboard_data)
    
    def get_recent_activities(self, company):
        """Get recent activities for a company"""
        activities = []
        
        # Recent notes
        recent_notes = company.company_notes.all()[:5]
        for note in recent_notes:
            activities.append({
                'type': 'note',
                'title': note.title or 'Note added',
                'date': note.created_at,
                'user': note.author.get_full_name() if note.author else 'Unknown'
            })
        
        # Recent opportunity activities
        for opp in company.opportunities.all()[:3]:
            recent_activities = opp.activities.all()[:2]
            for activity in recent_activities:
                activities.append({
                    'type': 'opportunity_activity',
                    'title': f"{activity.activity_type}: {activity.subject}",
                    'date': activity.created_at,
                    'user': activity.user.get_full_name() if activity.user else 'Unknown'
                })
        
        # Sort by date and return top 10
        activities.sort(key=lambda x: x['date'], reverse=True)
        return activities[:10]
    
    def get_upcoming_tasks(self, company):
        """Get upcoming tasks for a company"""
        upcoming = company.tasks.open().filter(
            due_date__gte=start_of_local_day(timezone.localdate())
        ).order_by('due_date')[:5]

        return TaskSerializer(upcoming, many=True).data

    @action(detail=False, methods=['get'])
    def debug(self, request):
        """Debug endpoint to find problematic companies"""
        import logging
        logger = logging.getLogger(__name__)

        results = {
            'total_companies': 0,
            'serialization_errors': [],
            'successful': [],
            'error_summary': {}
        }

        companies = Company.objects.all()
        results['total_companies'] = companies.count()

        for company in companies:
            try:
                # Try to serialize this specific company
                serializer = CompanySerializer(company)
                data = serializer.data
                results['successful'].append({
                    'id': str(company.id),
                    'name': company.name
                })
            except Exception as e:
                error_info = {
                    'id': str(company.id),
                    'name': company.name,
                    'error_type': type(e).__name__,
                    'industry': company.industry,
                    'country': company.country,
                }
                results['serialization_errors'].append(error_info)
                logger.error(f"Company {company.id} ({company.name}) serialization failed: {str(e)}")

                # Track error types
                error_type = type(e).__name__
                if error_type not in results['error_summary']:
                    results['error_summary'][error_type] = 0
                results['error_summary'][error_type] += 1

        return Response(results)


class ContactViewSet(BaseModelViewSet):
    """ViewSet for Contact management"""
    queryset = Contact.objects.select_related('company').all()
    serializer_class = ContactSerializer
    search_fields = ['name', 'email', 'phone', 'title', 'company__name']
    ordering_fields = ['name', 'email', 'created_at', 'updated_at', 'last_contacted', 'company__name']
    ordering = ['name']
    filterset_fields = ['company', 'contact_type', 'is_primary', 'is_active']


class NoteViewSet(BaseModelViewSet):
    """ViewSet for Note management"""
    queryset = Note.objects.all()
    serializer_class = NoteSerializer
    search_fields = ['title', 'text', 'tags']
    ordering_fields = ['created_at', 'priority', 'note_type']
    ordering = ['-created_at']
    filterset_fields = ['company', 'note_type', 'priority', 'is_private']
    
    def get_queryset(self):
        """Filter private notes based on user permissions"""
        queryset = super().get_queryset()
        user = self.request.user
        
        if user.role != 'Admin':
            # Non-admin users can't see private notes from others
            queryset = queryset.filter(
                Q(is_private=False) | Q(author=user)
            )

        # The list sorts every note on created_at (no index) before LIMIT, so joins there
        # would run over the whole table: it fetches the page's authors, companies and
        # contacts in three queries instead. A single note is joined.
        if self.action == 'list':
            queryset = queryset.prefetch_related('author', 'company', 'contact')
        else:
            queryset = queryset.select_related('author', 'company', 'contact')
        return queryset


class TaskViewSet(BaseModelViewSet):
    """ViewSet for Task management"""
    queryset = Task.objects.all()
    serializer_class = TaskSerializer
    search_fields = ['title', 'description']
    ordering_fields = ['created_at', 'due_date', 'priority', 'status', 'company__name', 'updated_at']
    ordering = ['-priority', 'due_date']
    permission_classes = [IsAuthenticated, TaskAssigneePermission]
    filterset_fields = [
        'company', 'assigned_to', 'priority', 'status', 'task_type',
        'related_opportunity', 'related_contract', 'related_contact',
    ]

    def get_queryset(self):
        return super().get_queryset().select_related(
            'company', 'assigned_to', 'created_by',
            'related_opportunity', 'related_contract', 'related_contact',
        ).prefetch_related('comments', 'comments__user')

    def perform_create(self, serializer):
        instance = serializer.save(created_by=self.request.user)
        self.log_action('CREATE', instance)
        # Send assignment email if assigned to someone else
        if instance.assigned_to and instance.assigned_to != self.request.user:
            self._send_assignment_email(instance, self.request.user)

    def perform_update(self, serializer):
        old_assigned = self.get_object().assigned_to
        instance = serializer.save()
        self.log_action('UPDATE', instance)
        # Send assignment email if assigned_to changed
        if instance.assigned_to and instance.assigned_to != old_assigned:
            self._send_assignment_email(instance, self.request.user)

    def _send_assignment_email(self, task, assigned_by):
        """Send email notification when a task is assigned."""
        import logging
        from django.conf import settings
        logger = logging.getLogger(__name__)
        if not task.assigned_to or not task.assigned_to.email:
            return
        try:
            due_str = task.due_date.strftime('%B %d, %Y') if task.due_date else 'No due date'
            subject = f'[BMAsia CRM] Task assigned: {task.title}'
            body_html = f"""
            <div style="font-family: Arial, sans-serif; max-width: 600px;">
                <div style="background: #FFA500; padding: 15px; color: white;">
                    <h2 style="margin: 0;">New Task Assigned</h2>
                </div>
                <div style="padding: 20px; border: 1px solid #e0e0e0;">
                    <p>Hi {task.assigned_to.first_name or task.assigned_to.username},</p>
                    <p><b>{assigned_by.get_full_name()}</b> assigned you a task:</p>
                    <table style="width: 100%; border-collapse: collapse; margin: 15px 0;">
                        <tr><td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold; width: 120px;">Task</td><td style="padding: 8px; border-bottom: 1px solid #eee;">{task.title}</td></tr>
                        <tr><td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold;">Company</td><td style="padding: 8px; border-bottom: 1px solid #eee;">{task.company.name}</td></tr>
                        <tr><td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold;">Priority</td><td style="padding: 8px; border-bottom: 1px solid #eee;">{task.priority}</td></tr>
                        <tr><td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold;">Due Date</td><td style="padding: 8px; border-bottom: 1px solid #eee;">{due_str}</td></tr>
                        {f'<tr><td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold;">Type</td><td style="padding: 8px; border-bottom: 1px solid #eee;">{task.task_type}</td></tr>' if task.task_type else ''}
                    </table>
                    {f'<p style="color: #666;">{task.description}</p>' if task.description else ''}
                    <p><a href="https://bmasia-crm-frontend.onrender.com/tasks" style="background: #FFA500; color: white; padding: 10px 20px; text-decoration: none; border-radius: 4px; display: inline-block;">View in CRM</a></p>
                </div>
                <div style="padding: 10px; color: #999; font-size: 12px;">
                    BMAsia CRM - Task Notification
                </div>
            </div>
            """
            from django.core.mail import send_mail
            send_mail(
                subject=subject,
                message=f'Task assigned: {task.title} - Company: {task.company.name} - Due: {due_str} - Priority: {task.priority}',
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[task.assigned_to.email],
                html_message=body_html,
                fail_silently=True,
            )
            logger.info(f"Task assignment email sent to {task.assigned_to.email} for task '{task.title}'")
        except Exception as e:
            logger.error(f"Failed to send task assignment email: {e}")

    @action(detail=False, methods=['get'])
    def my_tasks(self, request):
        """Get tasks for current user (admins see all, sales see assigned)"""
        tasks = self.get_queryset()
        if request.user.role in ('Sales',):
            tasks = tasks.filter(assigned_to=request.user)
        tasks = tasks.open()
        serializer = self.get_serializer(tasks, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def overdue(self, request):
        """Get overdue tasks"""
        overdue_tasks = [task for task in self.get_queryset() if task.is_overdue]
        serializer = self.get_serializer(overdue_tasks, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get', 'post'], url_path='comments')
    def comments(self, request, pk=None):
        """List or add comments on a task."""
        task = self.get_object()
        if request.method == 'GET':
            from crm_app.serializers import TaskCommentSerializer
            serializer = TaskCommentSerializer(task.comments.all(), many=True)
            return Response(serializer.data)
        else:
            from crm_app.serializers import TaskCommentSerializer
            serializer = TaskCommentSerializer(data={**request.data, 'task': task.id})
            serializer.is_valid(raise_exception=True)
            serializer.save(user=request.user, task=task)
            return Response(serializer.data, status=201)


class OpportunityViewSet(BaseModelViewSet):
    """ViewSet for Opportunity management"""
    queryset = Opportunity.objects.select_related(
        'company', 'owner', 'partner_company', 'duplicate_of',
    ).prefetch_related(
        'activities__user', 'activities__contact',
    ).all()
    serializer_class = OpportunitySerializer
    search_fields = ['name', 'company__name', 'notes']
    ordering_fields = ['created_at', 'expected_value', 'expected_close_date', 'stage']
    ordering = ['-expected_value', 'expected_close_date']
    filterset_class = OpportunityFilter

    def get_queryset(self):
        """Sales users only see their own opportunities"""
        return super().get_queryset().visible_to(self.request.user)

    def perform_update(self, serializer):
        """Date a deal when a person closes it on the website, and undate it when they reopen it.

        An agent's write is left as sent: agents also record deals that closed long ago.
        The reason and the duplicate link are cleared by the model, whoever reopens the deal.
        """
        from crm_app.auth_observability import JWT, SESSION, auth_method
        data = serializer.validated_data
        before = serializer.instance.stage
        stage = data.get('stage', before)
        if stage != before and auth_method(self.request) in (JWT, SESSION):
            if stage not in Opportunity.CLOSED_STAGES:
                data['actual_close_date'] = None
            elif not data.get('actual_close_date'):
                data['actual_close_date'] = business_today()
        super().perform_update(serializer)

    def perform_create(self, serializer):
        """Auto-create a follow-up task when an Opportunity is created."""
        instance = serializer.save()
        self.log_action('CREATE', instance)
        # Auto-create follow-up task assigned to the opportunity owner
        if instance.owner:
            Task.objects.create(
                company=instance.company,
                assigned_to=instance.owner,
                created_by=self.request.user,
                title=f"Follow up with {instance.company.name}",
                description=f"Follow up on opportunity: {instance.name}",
                priority='Medium',
                status='To Do',
                task_type='Follow-up',
                due_date=timezone.now() + timedelta(days=3),
                related_opportunity=instance,
            )

        # Auto-enroll in prospect sequences (new_opportunity trigger)
        try:
            from crm_app.services.prospect_enrollment_service import ProspectEnrollmentService
            enrolled = ProspectEnrollmentService.auto_enroll_new_opportunity(instance)
            if enrolled:
                import logging
                logging.getLogger(__name__).info(
                    f"Auto-enrolled {enrolled} sequence(s) for opportunity {instance.id}"
                )
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"Auto-enrollment failed for opportunity {instance.id}: {e}")

    @action(detail=False, methods=['get'])
    def pipeline(self, request):
        """Get sales pipeline data"""
        queryset = self.get_queryset().counted().new_business()

        pipeline_data = {}
        for stage, _ in Opportunity.STAGE_CHOICES:
            stage_opps = queryset.filter(stage=stage)
            values = stage_opps.value_by_currency()
            weighted = stage_opps.value_by_currency(weighted=True)
            pipeline_data[stage] = {
                'count': stage_opps.count(),
                'value': _single_total(values),
                'value_by_currency': values,
                'weighted_value': _single_total(weighted),
                'weighted_value_by_currency': weighted,
                'opportunities': OpportunitySerializer(stage_opps[:5], many=True).data
            }
        
        return Response(pipeline_data)
    
    @action(detail=True, methods=['post'])
    def advance_stage(self, request, pk=None):
        """Advance opportunity to next stage"""
        opportunity = self.get_object()
        
        stage_order = [choice[0] for choice in Opportunity.STAGE_CHOICES]
        current_index = stage_order.index(opportunity.stage)
        
        if current_index < len(stage_order) - 1:
            opportunity.stage = stage_order[current_index + 1]
            if opportunity.stage in Opportunity.CLOSED_STAGES and not opportunity.actual_close_date:
                opportunity.actual_close_date = business_today()
            opportunity.save()
            
            self.log_action('UPDATE', opportunity, {
                'stage': {'old': stage_order[current_index], 'new': opportunity.stage}
            })
            
            return Response({'message': f'Opportunity advanced to {opportunity.stage}'})
        
        return Response({'error': 'Opportunity is already at final stage'},
                       status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get'], url_path='export/pdf', permission_classes=[SalesOrAdminOnWebsite])
    def export_pdf(self, request):
        """
        GET /api/v1/opportunities/export/pdf/?stage=Won&company__billing_entity=BMAsia+Limited&search=...&owner=...&ordering=-expected_value

        Export filtered opportunities list as PDF.
        """
        from crm_app.services.sales_export_service import SalesExportService

        # Apply same filters as list view (no pagination)
        queryset = self.filter_queryset(self.get_queryset()).select_related('company', 'owner')

        # Lightweight data extraction (skip full serializer with activities)
        opportunities = []
        for opp in queryset[:500]:
            opportunities.append({
                'company_name': opp.company.name if opp.company else '',
                'company_billing_entity': opp.company.billing_entity if opp.company else '',
                'currency': opp.effective_currency,
                'name': opp.name,
                'service_type': opp.service_type or '',
                'stage': opp.stage,
                'expected_value': float(opp.expected_value or 0),
                'probability': opp.probability,
                'owner_name': opp.owner.get_full_name() if opp.owner else '',
                'expected_close_date': opp.expected_close_date.strftime('%Y-%m-%d') if opp.expected_close_date else '',
            })

        # Build filter description for header
        filters_applied = {}
        if request.query_params.get('stage'):
            filters_applied['Stage'] = request.query_params['stage']
        if request.query_params.get('company__billing_entity'):
            entity_val = request.query_params['company__billing_entity']
            filters_applied['Entity'] = entity_val
            filters_applied['_entity_raw'] = entity_val
        if request.query_params.get('service_type'):
            svc = request.query_params['service_type']
            filters_applied['Service'] = {**dict(Opportunity.SERVICE_TYPE_CHOICES), 'not_set': 'Not set'}.get(svc, svc)
        if request.query_params.get('search'):
            filters_applied['Search'] = request.query_params['search']
        if request.query_params.get('owner'):
            try:
                from django.contrib.auth import get_user_model
                User = get_user_model()
                owner = User.objects.get(id=request.query_params['owner'])
                filters_applied['Owner'] = owner.get_full_name()
            except Exception:
                filters_applied['Owner'] = request.query_params['owner']

        summary = {'total_count': len(opportunities)}

        export_service = SalesExportService()
        pdf_buffer = export_service.generate_opportunities_pdf(
            opportunities, filters_applied, summary
        )

        today = business_today().strftime('%Y-%m-%d')
        filename = f"Opportunities_{today}.pdf"

        response = HttpResponse(pdf_buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response

    @action(detail=False, methods=['get'], url_path='export/sales-performance-pdf', permission_classes=[SalesOrAdminOnWebsite])
    def export_sales_performance_pdf(self, request):
        """
        GET /api/v1/opportunities/export/sales-performance-pdf/?year=2026&entity=BMAsia+Limited&period_type=monthly

        Export sales performance summary as PDF.
        """
        from crm_app.services.sales_export_service import SalesExportService
        from collections import defaultdict

        year = int(request.query_params.get('year', business_today().year))
        entity_filter = request.query_params.get('entity', '')
        period_type = request.query_params.get('period_type', 'monthly')
        service_type_filter = request.query_params.get('service_type', '')

        # New business closed in the year. Every currency has its own part: amounts are never
        # added across currencies, and no deal is left out because of its currency.
        closed = self.get_queryset().counted().new_business().filter(actual_close_date__year=year).with_currency()
        if entity_filter:
            closed = closed.filter(company__billing_entity=entity_filter)
        if service_type_filter == 'not_set':
            closed = closed.filter(Q(service_type='') | Q(service_type__isnull=True))
        elif service_type_filter:
            closed = closed.filter(service_type=service_type_filter)

        main = 'THB' if entity_filter == Opportunity.THAI_ENTITY else 'USD'
        found = set(closed.order_by().values_list('deal_currency', flat=True)) or {main}
        reports = []
        for currency in sorted(found, key=lambda c: (c != main, c)):
            in_currency = closed.filter(deal_currency=currency)
            won_opps = list(in_currency.filter(stage='Won').select_related('company', 'owner'))
            lost_count = in_currency.filter(stage='Lost').count()

            # KPIs
            total_won_value = sum(float(opp.expected_value or 0) for opp in won_opps)
            deals_won = len(won_opps)
            avg_deal_size = total_won_value / deals_won if deals_won > 0 else 0
            total_deals = deals_won + lost_count
            win_rate = (deals_won / total_deals * 100) if total_deals > 0 else 0

            kpis = {
                'total_won_value': total_won_value,
                'deals_won': deals_won,
                'avg_deal_size': avg_deal_size,
                'win_rate': round(win_rate, 1),
            }

            # Period breakdown
            if period_type == 'monthly':
                month_names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                               'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
                period_map = {m: {'period': m, 'deals_won': 0, 'total_value': 0, 'avg_value': 0} for m in month_names}

                for opp in won_opps:
                    date = opp.actual_close_date or opp.updated_at
                    if hasattr(date, 'month'):
                        month_idx = date.month - 1
                        key = month_names[month_idx]
                        period_map[key]['deals_won'] += 1
                        period_map[key]['total_value'] += float(opp.expected_value or 0)

                period_breakdown = []
                for m in month_names:
                    p = period_map[m]
                    p['avg_value'] = p['total_value'] / p['deals_won'] if p['deals_won'] > 0 else 0
                    period_breakdown.append(p)
            else:
                quarters = ['Q1', 'Q2', 'Q3', 'Q4']
                period_map = {q: {'period': q, 'deals_won': 0, 'total_value': 0, 'avg_value': 0} for q in quarters}

                for opp in won_opps:
                    date = opp.actual_close_date or opp.updated_at
                    if hasattr(date, 'month'):
                        quarter_idx = (date.month - 1) // 3
                        key = quarters[quarter_idx]
                        period_map[key]['deals_won'] += 1
                        period_map[key]['total_value'] += float(opp.expected_value or 0)

                period_breakdown = []
                for q in quarters:
                    p = period_map[q]
                    p['avg_value'] = p['total_value'] / p['deals_won'] if p['deals_won'] > 0 else 0
                    period_breakdown.append(p)

            # Top 5 deals
            top_opps = sorted(won_opps, key=lambda o: float(o.expected_value or 0), reverse=True)[:5]
            top_deals = []
            for opp in top_opps:
                top_deals.append({
                    'company_name': opp.company.name if opp.company else '',
                    'name': opp.name,
                    'expected_value': float(opp.expected_value or 0),
                    'owner_name': opp.owner.get_full_name() if opp.owner else '',
                })

            reports.append({'currency': currency, 'kpis': kpis, 'period_breakdown': period_breakdown,
                            'top_deals': top_deals})

        pdf_buffer = SalesExportService().generate_sales_performance_pdf(
            reports, year, entity_filter, period_type, service_type=service_type_filter or None)

        filename = f"Sales_Performance_{year}.pdf"
        response = HttpResponse(pdf_buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response


class OpportunityActivityViewSet(BaseModelViewSet):
    """ViewSet for OpportunityActivity management"""
    queryset = OpportunityActivity.objects.all()
    serializer_class = OpportunityActivitySerializer
    search_fields = ['subject', 'description', 'outcome']
    ordering_fields = ['created_at', 'activity_type']
    ordering = ['-created_at']
    filterset_fields = ['opportunity', 'activity_type', 'user']


class ContractViewSet(BaseModelViewSet):
    """ViewSet for Contract management"""
    queryset = Contract.objects.select_related(
        'company', 'opportunity', 'quote', 'master_contract', 'renewed_from',
        'preamble_template', 'payment_template', 'activation_template'
    ).prefetch_related(
        'line_items', 'contract_zones', 'invoices', 'service_items', 'contract_documents'
    ).all()
    serializer_class = ContractSerializer
    search_fields = ['contract_number', 'company__name']
    ordering_fields = ['created_at', 'start_date', 'end_date', 'value', 'updated_at', 'company__name', 'contract_number']
    ordering = ['-start_date']
    filterset_fields = ['company', 'contract_type', 'status', 'auto_renew', 'is_active', 'contract_category', 'opportunity']

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action == 'list':
            # Everything ContractSerializer reads, fetched once per page (no per-row queries).
            from crm_app.services.list_querysets import contract_list_queryset
            queryset = contract_list_queryset(queryset)
        return queryset

    @action(detail=False, methods=['get'])
    def expiring_soon(self, request):
        """Get contracts expiring within 30 days"""
        expiring = [contract for contract in self.get_queryset() if contract.is_expiring_soon]
        serializer = self.get_serializer(expiring, many=True)
        return Response(serializer.data)

    @action(
        detail=False,
        methods=['get'],
        url_path='renewal-book',
        authentication_classes=[
            ReneRenewalBearerAuthentication,
            CrmJWTAuthentication,
            CrmSessionAuthentication,
            CrmTokenAuthentication,
        ],
        permission_classes=[IsReneRenewalReaderOrAuthenticatedUser],
    )
    def renewal_book(self, request):
        """Renewal Book — the CRM equivalent of a renewal-funnel month tab, agent-first.

        GET /api/v1/contracts/renewal-book/?year=2026&month=9[&currency=USD]
        Optional repeated contract_id=<canonical UUID> values return only those
        exact referenced contracts whose end_date is null. This lets sheet
        parity bind an undated CRM row without ever listing all undated rows or
        matching by company name.
        Returns every contract whose term ends in that month (up for renewal) with the
        renewal-relevant fields — corporate group, product (Soundtrack/Beat Breeze), zones,
        value, status, successor + its status, paid state, quarterly-billing flag — plus footer
        totals by product and by status. Built to retire the Google-Sheets funnel tabs.
        Tip: the funnel keeps USD (International) and THB (Thailand) on separate sheets — pass
        ?currency=USD or ?currency=THB to match one tab; omit it to see both (mixed-currency totals).
        """
        from crm_app.services.renewal_book_service import build_renewal_book
        try:
            data = build_renewal_book(
                request.query_params.get('year'),
                request.query_params.get('month'),
                request.query_params.get('currency') or None,
                request.query_params.getlist('contract_id'),
            )
        except (TypeError, ValueError):
            return Response(
                {'error': 'Required query params: year and month (1-12).',
                 'example': '/api/v1/contracts/renewal-book/?year=2026&month=9&currency=USD'},
                status=status.HTTP_400_BAD_REQUEST)
        return Response(data)

    @action(detail=True, methods=['post'])
    def send(self, request, pk=None):
        """Send contract via email with PDF attachment"""
        from crm_app.services.email_service import EmailService

        contract = self.get_object()
        email_service = EmailService()

        # Extract email parameters from request
        recipients = request.data.get('recipients', [])
        cc = request.data.get('cc', [])
        subject = request.data.get('subject')
        body = request.data.get('body')

        # Send email via EmailService (passes request for per-user SMTP)
        success, message = email_service.send_contract_email(
            contract_id=contract.id,
            recipients=recipients if recipients else None,
            cc=cc if cc else None,
            subject=subject if subject else None,
            body=body if body else None,
            sender='admin',  # Legacy parameter, will use request.user
            request=request   # Critical for per-user SMTP authentication
        )

        refusal = no_recipient_response(message)  # nobody set to receive it: 422 with a code
        if refusal is not None:
            return refusal
        if not success:
            if isinstance(message, dict):
                response_status = message.get('status_code', status.HTTP_409_CONFLICT)
                if not isinstance(response_status, int) or not 400 <= response_status <= 599:
                    response_status = status.HTTP_500_INTERNAL_SERVER_ERROR
                payload = {key: value for key, value in message.items() if key != 'status_code'}
                return Response(payload, status=response_status)
            return Response(
                {'error': safe_mail_message(request, message)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        # A Draft is Sent now; every other contract kept its status.
        old_status = contract.status
        contract.refresh_from_db()

        self.log_action('UPDATE', contract, {
            **({'status': {'old': old_status, 'new': contract.status}} if contract.status != old_status else {}),
            'action': 'Email sent',
            'recipients': recipients
        })

        return Response({
            'message': message,
            'status': contract.status
        })

    @action(detail=True, methods=['post'])
    def send_renewal_notice(self, request, pk=None):
        """Mark renewal notice as sent"""
        contract = self.get_object()
        contract.renewal_notice_sent = True
        contract.renewal_notice_date = business_today()
        contract.save()

        self.log_action('UPDATE', contract, {
            'renewal_notice_sent': {'old': False, 'new': True}
        })

        return Response({'message': 'Renewal notice marked as sent'})

    @action(detail=True, methods=['post'])
    def duplicate_for_renewal(self, request, pk=None):
        """
        Create a new contract as a renewal of the current one.
        - Copies all details, zones, service items, service locations and line items
        - Sets start_date = the day after the original end_date
        - Sets end_date = the last day of renewal_period_months (crm_app.dates.term_end)
        - Links new contract to original via renewed_from
        The renewal is created as a DRAFT (INC-20260622-e4cd8f): it must flow through
        Draft → Sent → Active like any contract, not be born 'Active' (signed/live) unsent.
        Its real CT number is deferred until it reaches Sent (it carries a DRAFT-xxxx until then).
        The original is NOT changed here: it stays in its current status and becomes Renewed
        only when the renewal itself becomes Active (services/contract_lifecycle.py).
        Everything runs in one transaction, so a failure leaves no orphan Draft.
        """
        from crm_app.dates import renewal_start, term_end

        with transaction.atomic():
            original = self.get_object()
            # Lock the original so two concurrent clicks cannot both pass the check below.
            original = Contract.objects.select_for_update().get(pk=original.pk)

            if original.end_date is None:
                return Response(
                    {'error': 'The contract has no end date, so the renewal term cannot be computed.'},
                    status=status.HTTP_400_BAD_REQUEST)

            # The original no longer leaves Active at draft time, so refuse a second
            # in-flight renewal instead of stacking duplicate drafts. An add-on is not a renewal.
            existing = (Contract.objects.filter(renewed_from=original, company_id=original.company_id)
                        .filter(status__in=['Draft', 'Sent', 'Active']).exclude(lifecycle_type='addon')
                        .order_by('created_at').first())
            if existing:
                return Response({
                    'error': (f'A renewal already exists for {original.contract_number}: '
                              f'{existing.contract_number} ({existing.status}).'),
                    'existing_renewal_id': str(existing.id),
                    'existing_renewal_number': existing.contract_number,
                    'existing_renewal_status': existing.status,
                }, status=status.HTTP_409_CONFLICT)

            # Calculate new dates
            new_start_date = renewal_start(original.end_date)
            renewal_months = original.renewal_period_months or 12
            new_end_date = term_end(new_start_date, renewal_months)

            # Create the new contract
            new_contract = Contract.objects.create(
                company=original.company,
                billing_entity=original.billing_entity,
                payment_schedule=original.payment_schedule,
                opportunity=None,  # New contract, no opportunity link
                # contract_number omitted on purpose → save() assigns a deferred DRAFT-xxxx; the real
                # CT number is minted only when the draft is advanced to Sent (INC-20260622-e4cd8f).
                contract_type=original.contract_type,
                service_type=original.service_type,
                status='Draft',
                start_date=new_start_date,
                end_date=new_end_date,
                value=original.value,
                currency=original.currency,
                auto_renew=original.auto_renew,
                renewal_period_months=original.renewal_period_months,
                is_active=False,  # Draft renewal is not live until it is signed/activated
                payment_terms=original.payment_terms,
                billing_frequency=original.billing_frequency,
                discount_percentage=original.discount_percentage,
                notes=f"Renewal of {original.contract_number}",
                soundtrack_account_id=original.soundtrack_account_id,
                renewed_from=original,
                send_renewal_reminders=original.send_renewal_reminders,
                contract_category=original.contract_category,
                master_contract=original.master_contract,
                lifecycle_type='renewal',
                property_name=original.property_name,
                # Content fields — REAL field names. The previous kwargs (corporate_parent, preamble_text,
                # payment_terms_text, activation_terms_text, custom_*, service_package_items) are NOT Contract
                # fields and raised AttributeError → HTTP 500 on EVERY call (self-audit 2026-07-02).
                preamble_template=original.preamble_template,
                preamble_custom=original.preamble_custom,
                payment_template=original.payment_template,
                payment_custom=original.payment_custom,
                activation_template=original.activation_template,
                activation_custom=original.activation_custom,
                custom_terms=original.custom_terms,
                show_zone_pricing_detail=original.show_zone_pricing_detail,
                price_per_zone=original.price_per_zone,
                custom_service_items=original.custom_service_items,
                bmasia_contact_name=original.bmasia_contact_name,
                bmasia_contact_title=original.bmasia_contact_title,
                bmasia_contact_email=original.bmasia_contact_email,
                customer_contact_name=original.customer_contact_name,
                customer_contact_title=original.customer_contact_title,
            )

            # Copy the zones still covered by the original. ContractZone.start_date is required,
            # so each link starts with the renewal term; ended links stay on the original as history.
            zone_ids = list(original.contract_zones.filter(is_active=True)
                            .values_list('zone_id', flat=True).distinct())
            ContractZone.objects.bulk_create([
                ContractZone(contract=new_contract, zone_id=zone_id,
                             start_date=new_start_date, is_active=True)
                for zone_id in zone_ids
            ])

            # Copy service_items (M2M — cannot be passed to create())
            if original.service_items.exists():
                new_contract.service_items.set(original.service_items.all())
            # Copy service locations — the canonical rows that drive the contract PDF product/zone table
            for loc in original.service_locations.all():
                new_contract.service_locations.create(
                    location_name=loc.location_name, platform=loc.platform,
                    custom_service_name=loc.custom_service_name, sort_order=loc.sort_order, price=loc.price)
            # Copy line items
            for li in original.line_items.all():
                new_contract.line_items.create(
                    product_service=li.product_service, description=li.description, quantity=li.quantity,
                    unit_price=li.unit_price, discount_percentage=li.discount_percentage,
                    tax_rate=li.tax_rate, line_total=li.line_total)

            self.log_action('CREATE', new_contract, {
                'action': 'Renewal draft created',
                'renewed_from': str(original.id),
                'original_contract_number': original.contract_number,
                'original_status': original.status,
                'original_status_changed': False,
            })

        serializer = self.get_serializer(new_contract)
        return Response({
            'message': (f'Renewal draft {new_contract.contract_number} created (Draft → send → sign to activate). '
                        f'{original.contract_number} stays {original.status} until the renewal becomes Active.'),
            'new_contract': serializer.data,
            'original_status': original.status,
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'])
    def pdf(self, request, pk=None):
        """Generate and download PDF for contract based on template's pdf_format or contract_category"""
        contract = self.get_object()
        from crm_app.services.contract_player_boxes import contract_player_box_variant_error
        player_box_error = contract_player_box_variant_error(contract)
        if player_box_error:
            return Response({
                'error': player_box_error,
                'code': 'PLAYER_BOX_VARIANT_INVALID',
            }, status=status.HTTP_409_CONFLICT)
        from crm_app.services.document_context import effective_billing_entity
        try:
            effective_billing_entity(contract)
        except ValueError as exc:
            return Response({'error': str(exc), 'code': 'UNSUPPORTED_BILLING_ENTITY'}, status=422)
        from crm_app.services.contract_service_locations import (
            pricing_mismatch_message,
            service_location_pricing_mismatch,
        )

        mismatch = service_location_pricing_mismatch(contract)
        if mismatch:
            return Response(
                {
                    'error': 'Contract PDF blocked because pricing does not reconcile.',
                    'detail': pricing_mismatch_message(mismatch),
                    'evidence': {
                        'zone_count': mismatch['zone_count'],
                        'expected_value': str(mismatch['expected_value']),
                        'actual_value': str(mismatch['actual_value']),
                        'currency': mismatch['currency'],
                    },
                },
                status=status.HTTP_409_CONFLICT,
            )

        # Determine PDF format: prefer template's pdf_format, fallback to contract_category
        pdf_format = 'standard'  # default
        if contract.preamble_template and contract.preamble_template.pdf_format:
            pdf_format = contract.preamble_template.pdf_format
        elif contract.contract_category:
            pdf_format = contract.contract_category

        # Route to appropriate PDF generator
        if pdf_format == 'corporate_master':
            return self._generate_master_agreement_pdf(contract)
        elif pdf_format == 'participation':
            return self._generate_participation_agreement_pdf(contract)
        else:  # standard
            return self._generate_principal_terms_pdf(contract)

    @action(detail=True, methods=['get'], url_path='preview-pdf')
    def preview_pdf(self, request, pk=None):
        """Watermarked review only: no document, sequence, audit, or status write."""
        from django.conf import settings
        if not settings.COMMERCIAL_DOCUMENT_V2_PREVIEW_ENABLED:
            return Response({'error': 'Document preview is disabled.'}, status=404)
        raw_request = getattr(request, '_request', request)
        raw_request._bmasia_suppress_pdf_activity = True
        raw_request._bmasia_contract_preview = True
        response = self.pdf(request, pk=pk)
        if response.status_code == 200:
            # Native corporate forms retain their geometry; watermark a copy.
            if response.get('X-BMAsia-Renderer') != 'contract-v2':
                from crm_app.contract_pdf_v2 import watermark_native_pdf
                response.content = watermark_native_pdf(response.content)
            response['Content-Disposition'] = 'inline; filename="PREVIEW_ONLY_Contract.pdf"'
            response['Cache-Control'] = 'private, no-store, max-age=0'
            response['Pragma'] = 'no-cache'
        return response

    def _contract_v2_enabled(self, contract):
        # Permanent owner-approved product rule: legal/template identity may
        # select content, never the retired BMAsia renderer. The former live
        # flag remains configuration-compatible but cannot restore old output.
        return True

    def _contract_v2_response(self, contract, body, title):
        from django.conf import settings
        from crm_app.contract_pdf_v2 import build_contract_pdf
        request = getattr(self, 'request', None)
        raw_request = getattr(request, '_request', request)
        try:
            data = build_contract_pdf(
                contract, body, title=title,
                logo_path=os.path.join(settings.BASE_DIR, 'crm_app', 'static', 'crm_app', 'images', 'bmasia_logo.png'),
                preview=getattr(raw_request, '_bmasia_contract_preview', False),
            )
        except ValueError as exc:
            return Response({'error': str(exc), 'code': 'UNSUPPORTED_BILLING_ENTITY'}, status=422)
        response = HttpResponse(data, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="Contract_{contract.contract_number}.pdf"'
        response['X-BMAsia-Renderer'] = 'contract-v2'
        self.log_action('VIEW', contract, {'action': 'Contract PDF generated (v2)', 'contract_number': contract.contract_number})
        return response

    @action(detail=True, methods=['get'], url_path='proforma-pdf')
    def proforma_pdf(self, request, pk=None):
        """Generate the PROFORMA INVOICE PDF for this contract.

        Standalone advance-payment document in the approved commercial design: sent
        with the renewal pack so the customer can raise a PO / pay before the
        service period starts. Creates NO Invoice row and touches no
        AR/revenue-recognition/receipt logic — the official tax invoice still
        issues on payment via the Invoice flow. See crm_app/proforma_pdf.py.
        """
        from django.conf import settings
        import os

        contract = self.get_object()

        # Entity block — same resolution as the quote/contract PDFs
        billing_entity = effective_billing_entity(contract)
        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            entity = {
                'name': 'BMAsia (Thailand) Co., Ltd.',
                'address': '725 S-Metro Building, Suite 144, Level 20, Sukhumvit Road, Klongtan Nuea Watthana, Bangkok 10110, Thailand',
                'phone': '+66 2153 3520',
                'tax': '0105548025073',
                'bank': 'TMBThanachart Bank, Thonglor Soi 17 Branch',
                'swift': 'TMBKTHBK',
                'account': '916-1-00579-9',
                'payment_terms_default': 'by bank transfer on a net received, paid in full basis, with no offset to BMA\'s TMB-Thanachart Bank, Bangkok, Thailand due immediately on invoicing to activate the music subscription. All outbound and inbound bank transfer fees are borne by the Client in remitting payments as invoiced less Withholding Tax required by Thai Law.',
                'billing_entity': billing_entity,
            }
        else:  # BMAsia Limited (Hong Kong)
            entity = {
                'name': 'BMAsia Limited',
                'address': '22nd Floor, Tai Yau Building, 181 Johnston Road, Wanchai, Hong Kong',
                'phone': '+66 2153 3520',
                'tax': None,
                'bank': 'HSBC, HK',
                'swift': 'HSBCHKHHHKH',
                'account': '808-021570-838',
                'payment_terms_default': 'by bank transfer on a net received, paid in full basis, with no offset to BMA\'s HSBC Bank, Hong Kong due immediately as invoiced to activate the music subscription. All Bank transfer fees, and all taxes are borne by the Client in remitting payments as invoiced.',
                'billing_entity': billing_entity,
            }

        from crm_app.proforma_pdf import build_proforma_pdf
        logo_path = os.path.join(settings.BASE_DIR, 'crm_app', 'static', 'crm_app', 'images', 'bmasia_logo.png')
        pdf_data = build_proforma_pdf(
            contract, entity, logo_path,
            format_address_multiline=format_address_multiline,
        )

        ref = contract.contract_number or str(contract.id)[:8]
        response = HttpResponse(pdf_data, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="Proforma_PF-{ref}.pdf"'
        response['X-BMAsia-Renderer'] = 'proforma-v2'
        return response

    @action(detail=True, methods=['get'])
    def standard_terms(self, request, pk=None):
        """
        Get the appropriate Standard Terms and Conditions PDF based on billing entity.

        Returns the StaticDocument PDF for:
        - 'standard_terms_th' for Thailand/Hong Kong entities
        - 'standard_terms_intl' for international entities
        """
        from django.http import FileResponse, Http404
        from .models import StaticDocument

        contract = self.get_object()
        company = contract.company

        # Determine which standard terms to use based on billing entity
        if effective_billing_entity(contract) == 'BMAsia (Thailand) Co., Ltd.':
            document_type = 'standard_terms_th'
        else:
            document_type = 'standard_terms_intl'

        # Get the active static document
        try:
            static_doc = StaticDocument.objects.filter(
                document_type=document_type,
                is_active=True
            ).latest('created_at')
        except StaticDocument.DoesNotExist:
            return Response(
                {
                    'error': f'No active Standard Terms document found for type: {document_type}',
                    'detail': 'Please upload the Standard Terms PDF in the Django admin under Static Documents.'
                },
                status=404
            )

        # Return the file
        try:
            response = FileResponse(static_doc.file.open('rb'), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="Standard_Terms_{contract.contract_number}.pdf"'

            # Log activity
            self.log_action('VIEW', contract, {
                'action': 'Standard Terms PDF downloaded',
                'contract_number': contract.contract_number,
                'document_type': document_type,
                'document_version': static_doc.version
            })

            return response
        except Exception as e:
            return Response(
                {
                    'error': internal_error_text(request, e, 'Failed to retrieve Standard Terms document'),
                },
                status=500
            )

    @staticmethod
    def _is_hilton_full_template(contract):
        """Identify the maintained Hilton HPA without trusting its mutable format."""
        template = getattr(contract, 'preamble_template', None)
        if not template:
            return False
        template_id = getattr(template, 'pk', None)
        if template_id is None:
            template_id = getattr(template, 'id', None)
        template_name = (getattr(template, 'name', '') or '').strip().casefold()
        return str(template_id) in HILTON_FULL_TEMPLATE_IDS or template_name in HILTON_FULL_TEMPLATE_NAMES

    def _resolve_template_contact(self, contract):
        """Resolve one coherent customer contact for template substitution.

        Contract-level fields are authoritative because renewals may intentionally
        name a hotel contact who is not linked to the billing Company record. A
        Hilton HPA never falls back to an arbitrary Company contact.
        """
        explicit = {
            'name': (getattr(contract, 'customer_contact_name', '') or '').strip(),
            'email': (getattr(contract, 'customer_contact_email', '') or '').strip(),
            'title': (getattr(contract, 'customer_contact_title', '') or '').strip(),
            'source': 'contract',
            'ambiguous': False,
        }
        if explicit['name'] and explicit['email']:
            return explicit
        if (explicit['name'] or explicit['email'] or explicit['title']) and self._is_hilton_full_template(contract):
            return explicit

        company = getattr(contract, 'company', None)
        contacts = getattr(company, 'contacts', None) if company else None
        if not contacts:
            return {'name': '', 'email': '', 'title': '', 'source': 'missing', 'ambiguous': False}

        primary_contacts = contacts.filter(is_primary=True, is_active=True)
        try:
            primary_count = primary_contacts.count()
        except TypeError:  # list-like test doubles
            primary_count = len(primary_contacts)
        if primary_count == 1:
            primary = primary_contacts.first()
            return {
                'name': (getattr(primary, 'name', '') or '').strip(),
                'email': (getattr(primary, 'email', '') or '').strip(),
                'title': (getattr(primary, 'title', '') or '').strip(),
                'source': 'company_primary',
                'ambiguous': False,
            }
        if primary_count > 1:
            return {'name': '', 'email': '', 'title': '', 'source': 'company_primary', 'ambiguous': True}

        if self._is_hilton_full_template(contract):
            return {'name': '', 'email': '', 'title': '', 'source': 'missing', 'ambiguous': False}

        # Preserve the historic fallback for unrelated templates.
        fallback = contacts.filter(is_active=True).first() or contacts.first()
        if fallback:
            return {
                'name': (getattr(fallback, 'name', '') or '').strip(),
                'email': (getattr(fallback, 'email', '') or '').strip(),
                'title': (getattr(fallback, 'title', '') or '').strip(),
                'source': 'company_fallback',
                'ambiguous': False,
            }
        return {'name': '', 'email': '', 'title': '', 'source': 'missing', 'ambiguous': False}

    def _template_service_labels(self, contract):
        """Return de-duplicated customer-facing products from canonical location rows."""
        service_locations = getattr(contract, 'service_locations', None)
        locations = list(service_locations.all()) if service_locations else []
        if locations:
            sources = locations
        else:
            sources = list(_document_zones(contract))

        labels = []
        for source in sources:
            platform = (getattr(source, 'platform', '') or '').strip().casefold()
            if platform == 'soundtrack':
                label = 'Soundtrack Your Brand'
            elif platform == 'beatbreeze':
                label = 'Beat Breeze'
            elif platform == 'custom':
                label = self._canonical_product_label(getattr(source, 'custom_service_name', ''))
            else:
                label = ''
            label = (label or '').strip()
            if label and label not in labels:
                labels.append(label)
        return labels

    @staticmethod
    def _template_zone_count(contract):
        """Count rendered zones, including newline-separated location names."""
        service_locations = getattr(contract, 'service_locations', None)
        locations = list(service_locations.all()) if service_locations else []
        if locations:
            return sum(
                len([name for name in str(getattr(loc, 'location_name', '')).splitlines() if name.strip()]) or 1
                for loc in locations
            )
        return _document_zone_count(contract)

    @staticmethod
    def _hilton_attachment_b(contract):
        """Return the approved document explicitly titled as Hilton Attachment/Exhibit B."""
        documents = getattr(contract, 'contract_documents', None)
        if not documents:
            return None
        candidates = documents.filter(
            is_official=True,
            document_type='insurance',
        ).order_by('-uploaded_at', '-id')
        return next(
            (
                document for document in candidates
                if re.search(r'\b(?:Attachment|Exhibit)\s+B\b', document.title, flags=re.IGNORECASE)
            ),
            None,
        )

    def _hilton_template_pdf_blockers(self, contract):
        """Return actionable reasons a fresh Hilton HPA signing copy is unsafe."""
        from crm_app.contract_pdf_v2 import full_template_source, ContractTailoringClarification
        template = contract.preamble_template
        try:
            content, _ = full_template_source(contract)
        except ContractTailoringClarification as exc:
            return [{'code': 'clarification_required', 'detail': str(exc), 'evidence': exc.payload()}]
        rendered = self._substitute_template_variables(content, contract, escape_for_paragraph=False)
        blockers = []

        def add(code, detail, evidence=None):
            item = {'code': code, 'detail': detail}
            if evidence:
                item['evidence'] = evidence
            blockers.append(item)

        if (getattr(template, 'pdf_format', '') or 'standard') != 'standard':
            add(
                'unsupported_hilton_pdf_format',
                'The Hilton International template must use the standard full-template renderer; the legacy participation/master renderers contain different legal text.',
                {'configured_pdf_format': getattr(template, 'pdf_format', '')},
            )

        contact = self._resolve_template_contact(contract)
        if contact['ambiguous']:
            add('ambiguous_hotel_contact', 'More than one active primary contact is linked to the contract company.')
        elif not contact['name'] or not contact['email']:
            add(
                'missing_hotel_contact',
                'Provide one verified hotel contact name and email on the contract, or one active primary contact on its company.',
            )

        bmasia_contact_tokens = {
            '{{bmasia_contact_name}}',
            '{{bmasia_contact_email}}',
            '{{bmasia_contact_title}}',
        }
        if any(token in content for token in bmasia_contact_tokens):
            if not (getattr(contract, 'bmasia_contact_name', '') or '').strip() or not (
                getattr(contract, 'bmasia_contact_email', '') or ''
            ).strip():
                add(
                    'missing_bmasia_contact',
                    'The Hilton template requests a BMAsia contact; provide a verified contract-level name and email.',
                )

        labels = self._template_service_labels(contract)
        service_locations = list(contract.service_locations.all())
        if any(not (getattr(location, 'location_name', '') or '').strip() for location in service_locations):
            add(
                'missing_service_location_name',
                'Every Hilton service-location row must have a verified rendered zone/location name.',
            )
        if not labels:
            add('missing_service_product', 'Add a verified product/service location before generating the Hilton HPA.')
        else:
            expected = {label.casefold() for label in labels}
            dynamic_product_tokens = ('{{service_product_name}}', '{{service_product_managed_name}}')
            uses_dynamic_product = any(token in content for token in dynamic_product_tokens)
            content_lower = content.casefold()
            static_products = {
                static_label.casefold()
                for static_label in ('Soundtrack Your Brand', 'Beat Breeze')
                if f'{static_label} - Managed'.casefold() in content_lower
            }
            has_static_conflict = bool(static_products - expected)
            if has_static_conflict or (not uses_dynamic_product and static_products != expected):
                add(
                    'service_product_mismatch',
                    'The Hilton template managed-service wording does not represent every canonical contract service product.',
                    {
                        'template_labels': sorted(static_products),
                        'contract_labels': labels,
                        'required_template_token': '{{service_product_managed_name}}',
                    },
                )

        allowed_special = {
            'zones_table', 'signature_blocks', 'signature_blocks_hotel_2_witness_4',
        }
        if (
            re.search(r'\{\{\s*signature_blocks_hotel_2_witness_4\s*\}\}', content)
            and self._hilton_witness_layout_has_stored_signer_data(contract)
        ):
            add(
                'hilton_witness_layout_has_stored_signer_data',
                'Clear the stored customer signatory fields before using the blank Hilton witness layout; named authority must not be suppressed.',
            )
        unresolved = sorted({
            payload.strip() or '<empty>'
            for payload in re.findall(r'\{\{(.*?)\}\}', rendered, flags=re.DOTALL)
            if (payload.strip() or '<empty>') not in allowed_special
        })
        balanced_tokens_removed = re.sub(r'\{\{.*?\}\}', '', rendered, flags=re.DOTALL)
        if '{' in balanced_tokens_removed or '}' in balanced_tokens_removed:
            unresolved.append('<malformed-template-delimiter>')
            unresolved = sorted(set(unresolved))
        if unresolved:
            add(
                'unresolved_template_variables',
                'The Hilton template contains variables the renderer cannot resolve.',
                {'variables': unresolved},
            )

        enter_placeholders = sorted(set(re.findall(
            r'\[\s*(?:enter|insert|tbd|to be confirmed)[^\]]*\]',
            rendered,
            flags=re.IGNORECASE,
        )))
        if re.search(
            r'\[\s*(?:enter|insert|tbd|to be confirmed)(?:(?!\]).)*$',
            rendered,
            flags=re.IGNORECASE | re.DOTALL,
        ):
            enter_placeholders.append('<unclosed-bracketed-source-placeholder>')
            enter_placeholders = sorted(set(enter_placeholders))
        if enter_placeholders:
            add(
                'unresolved_source_placeholders',
                'Replace bracketed source placeholders with approved facts; signature/date execution blanks remain allowed.',
                {'placeholders': enter_placeholders},
            )

        company = getattr(contract, 'company', None)
        if (
            company
            and getattr(company, 'billing_entity', '') == 'BMAsia Limited'
            and '0105548025073' in rendered
        ):
            add(
                'supplier_entity_identifier_mismatch',
                'The Hilton template prints BMAsia Thailand\'s tax identifier for a BMAsia Limited Hong Kong contract.',
                {'printed_identifier': '0105548025073'},
            )

        legal_name = ((getattr(company, 'legal_entity_name', '') or getattr(company, 'name', '')) if company else '').strip()
        trading_name = (
            getattr(contract, 'property_name', '') or (getattr(company, 'name', '') if company else '')
        ).strip()
        if legal_name and trading_name and legal_name.casefold() != trading_name.casefold():
            reversed_relationship = f'{trading_name} (trading as {legal_name})'
            if reversed_relationship.casefold() in rendered.casefold():
                add(
                    'reversed_legal_trading_names',
                    'Use the legal contracting entity first and the hotel/property trading name second.',
                    {'legal_name': legal_name, 'trading_name': trading_name},
                )

        if re.search(r'\b(?:Attachment|Exhibit)\s+B\b', rendered, flags=re.IGNORECASE):
            approved_attachment = self._hilton_attachment_b(contract)
            if approved_attachment:
                add(
                    'attachment_b_not_assembled',
                    'An approved Hilton Attachment/Exhibit B is recorded, but this renderer cannot yet prove a complete integrity-preserving package.',
                )
            else:
                add(
                    'missing_attachment_b',
                    'Attach the approved Hilton Attachment/Exhibit B as an official insurance contract document with the matching title.',
                )

        return blockers

    def _template_layout_pieces(self, content):
        """The parts of a full template body laid out as separate Paragraphs.

        Mirrors the splits in _generate_principal_terms_pdf: the zones table,
        the signature layouts, page-break markers and the heading kept with
        the zones table.
        """
        from crm_app.contract_signature_layouts import SIGNATURE_LAYOUT_TOKEN_PATTERN
        zones = r'\{\{\s*zones_table\s*\}\}'
        page_break = r'(?:<br/>)*\s*(?:<b>)?---(?:</b>)?\s*(?:<br/>)*'
        pieces = re.split(zones + '|' + SIGNATURE_LAYOUT_TOKEN_PATTERN + '|' + page_break, content)
        for before in re.split(zones, content)[:-1]:
            before = re.split(SIGNATURE_LAYOUT_TOKEN_PATTERN, before)[-1]
            bulk, heading, _ = self._split_template_zones_preamble(before)
            pieces += re.split(page_break, bulk) + [heading]
        return [piece for piece in pieces if piece]

    @staticmethod
    def _split_template_zones_preamble(content):
        """Separate the final zones heading and preserve an intentional page break."""
        separator_pattern = r'(?:<br\s*/?>)*\s*(?:<b>)?(?<!-)---(?!-)(?:</b>)?\s*(?:<br\s*/?>)*'

        def split_heading(value):
            value = re.sub(r'(?:<br\s*/?>\s*)+$', '', value, flags=re.IGNORECASE).strip()
            if not value:
                return '', ''

            def looks_like_heading(candidate):
                plain = re.sub(r'<[^>]+>', '', candidate).strip()
                return len(plain) <= 200 and (
                    plain.endswith(':') or 'description of the services' in plain.casefold()
                )

            double_breaks = list(re.finditer(r'(?:<br\s*/?>\s*){2,}', value, flags=re.IGNORECASE))
            if double_breaks:
                last_break = double_breaks[-1]
                candidate = value[last_break.end():].strip()
                if candidate:
                    return value[:last_break.start()].rstrip(), candidate

            single_breaks = list(re.finditer(r'<br\s*/?>', value, flags=re.IGNORECASE))
            if single_breaks:
                last_break = single_breaks[-1]
                candidate = value[last_break.end():].strip()
                if looks_like_heading(candidate):
                    return value[:last_break.start()].rstrip(), candidate

            if looks_like_heading(value):
                return '', value
            return value, ''

        page_breaks = list(re.finditer(separator_pattern, content, flags=re.IGNORECASE))
        if page_breaks:
            last_break = page_breaks[-1]
            prefix = content[:last_break.start()].rstrip()
            suffix = content[last_break.end():].strip()
            if suffix:
                suffix_bulk, heading = split_heading(suffix)
                if heading and not suffix_bulk:
                    return prefix, heading, True
                if heading:
                    combined_bulk = f'{prefix}<br/>---<br/>{suffix_bulk}' if prefix else f'---<br/>{suffix_bulk}'
                    return combined_bulk, heading, False
                return content.strip(), '', False

            prefix_bulk, heading = split_heading(prefix)
            if heading:
                return prefix_bulk, heading, True
            return prefix, '', True

        bulk, heading = split_heading(content)
        return bulk, heading, False

    def _hilton_template_blocked_response(self, contract, blockers):
        return Response(
            {
                'error': 'Hilton Participation Agreement PDF blocked because required source data is incomplete or inconsistent.',
                'detail': 'Resolve every blocker against an approved source, then generate a fresh PDF.',
                'template': contract.preamble_template.name,
                'contract_number': contract.contract_number,
                'blockers': blockers,
            },
            status=status.HTTP_409_CONFLICT,
        )

    def _reject_hilton_legacy_renderer(self, contract):
        """Prevent the mutable pdf_format field from selecting obsolete Hilton legal text."""
        if not self._is_hilton_full_template(contract):
            return None
        blockers = self._hilton_template_pdf_blockers(contract)
        if not any(item['code'] == 'unsupported_hilton_pdf_format' for item in blockers):
            blockers.insert(0, {
                'code': 'unsupported_hilton_pdf_format',
                'detail': 'Hilton International must be rendered through its standard full-template path, not a legacy renderer.',
                'evidence': {'configured_pdf_format': getattr(contract.preamble_template, 'pdf_format', '')},
            })
        return self._hilton_template_blocked_response(contract, blockers)

    def _substitute_template_variables(self, content, contract, *, escape_for_paragraph=True):
        """Replace template variables with actual values.

        The result is Paragraph markup, so every value is escaped by default.
        Pass escape_for_paragraph=False only for analysis that never renders.
        """
        company = contract.company
        from crm_app.commercial_pdf import entity_profile_for
        issuer = entity_profile_for(effective_billing_entity(contract))

        contact = self._resolve_template_contact(contract)

        # Get venue/zone names — prefer service_locations, fall back to legacy zones
        service_locs = contract.service_locations.all()
        if service_locs.exists():
            venue_names = ', '.join([loc.location_name for loc in service_locs])
            zone_count_str = str(self._template_zone_count(contract))
        else:
            zones = _document_zones(contract)
            venue_names = ', '.join([z.name for z in zones]) if zones.exists() else ''
            zone_count_str = str(_document_zone_count(contract))

        service_labels = self._template_service_labels(contract)

        replacements = {
            '{{issuer_name}}': issuer['name'],
            '{{issuer_address}}': issuer['address'],
            '{{issuer_tax_id}}': issuer.get('tax') or '',
            '{{issuer_registration_number}}': issuer.get('registration_number') or '',
            '{{issuer_bank}}': issuer['bank'],
            '{{issuer_account}}': issuer['account'],
            '{{issuer_swift}}': issuer['swift'],
            # Company & Client Info
            '{{company_name}}': company.name if company else '',
            '{{legal_entity_name}}': customer_legal_entity_name(company),
            '{{company_legal_name}}': customer_legal_entity_name(company),  # alias
            '{{client_address}}': self._format_company_address(company) if company else '',
            '{{company_address}}': self._format_company_address(company) if company else '',  # alias
            '{{contact_name}}': contact['name'],
            '{{contact_email}}': contact['email'],
            '{{contact_title}}': contact['title'],
            '{{customer_contact_name}}': contact['name'],
            '{{customer_contact_email}}': contact['email'],
            '{{customer_contact_title}}': contact['title'],
            '{{hotel_legal_name}}': customer_legal_entity_name(company),
            '{{hotel_trading_name}}': getattr(contract, 'property_name', '') or company.name if company else '',

            # Contract Details
            '{{contract_number}}': contract.contract_number or '',
            '{{start_date}}': contract.start_date.strftime('%d %B %Y') if contract.start_date else '',
            '{{end_date}}': contract.end_date.strftime('%d %B %Y') if contract.end_date else '',
            '{{agreement_date}}': contract.start_date.strftime('%d %B %Y') if contract.start_date else '',
            '{{value}}': f"{contract.currency} {contract.value:,.2f}" if contract.value else '',
            '{{currency}}': contract.currency or '',
            '{{billing_frequency}}': contract.billing_frequency or '',
            '{{payment_terms}}': contract.payment_terms or '',

            # Venue & Zones
            '{{venue_names}}': venue_names,
            '{{number_of_zones}}': zone_count_str,
            '{{zone_count}}': zone_count_str,  # alias
            '{{music_zone_label}}': f"{zone_count_str} music {'zone' if zone_count_str == '1' else 'zones'}",
            '{{service_product_name}}': ' and '.join(service_labels),
            '{{service_product_managed_name}}': (
                f"{' and '.join(service_labels)} - Managed" if service_labels else ''
            ),

            # Named BMAsia operational contact (never inferred from unrelated users/settings)
            '{{bmasia_contact_name}}': getattr(contract, 'bmasia_contact_name', '') or '',
            '{{bmasia_contact_email}}': getattr(contract, 'bmasia_contact_email', '') or '',
            '{{bmasia_contact_title}}': getattr(contract, 'bmasia_contact_title', '') or '',

            # Signatories
            '{{client_signatory_name}}': contract.customer_signatory_name or '',
            '{{client_signatory_title}}': contract.customer_signatory_title or '',

            # Duration & Multi-year pricing
            '{{duration}}': _format_duration(contract.start_date, contract.end_date) if contract.start_date and contract.end_date else '',
            '{{value_amount}}': f"{contract.value:,.2f}" if contract.value else '',
            '{{annual_value}}': f"{contract.currency} {contract.value:,.2f}" if contract.value else '',
            '{{total_contract_value}}': f"{contract.currency} {contract.value:,.2f}" if contract.value else '',
            '{{total_contract_value_amount}}': f"{contract.value:,.2f}" if contract.value else '',
            '{{billing_note}}': '',
            '{{rate_per_zone}}': '',
        }

        # Compute Total Contract Value and billing note for multi-year deals
        if contract.start_date and contract.end_date and contract.value:
            dur_months = _duration_months(contract.start_date, contract.end_date)
            if dur_months > 12:
                tcv = _contract_total_contract_value(float(contract.value), dur_months, contract)
                replacements['{{total_contract_value}}'] = f"{contract.currency} {tcv:,.2f}"
                replacements['{{total_contract_value_amount}}'] = f"{tcv:,.2f}"
                effective_tax = float(contract.tax_rate) if contract.tax_rate is not None else 0.0
                vat_suffix = f" + {effective_tax:.0f}% VAT" if effective_tax > 0 else ""
                if _contract_line_items_cover_full_term(contract, dur_months):
                    replacements['{{billing_note}}'] = f"Total for the full term: {contract.currency} {contract.value:,.2f}{vat_suffix}."
                else:
                    replacements['{{billing_note}}'] = f"Invoiced annually at {contract.currency} {contract.value:,.2f}{vat_suffix} per year."

        # Compute rate per zone
        if contract.value:
            zone_count = int(zone_count_str) if zone_count_str.isdigit() and int(zone_count_str) > 0 else 0
            if zone_count > 0:
                rate = float(contract.value) / zone_count
                replacements['{{rate_per_zone}}'] = f"{contract.currency} {rate:,.2f}"

        # "{{soundtrack_price_per_zone|THB 14,000.00}}": this contract's own
        # per-zone price for the service, so an annex price list cannot
        # contradict the contract (defect sd-68b370ab31211634).
        content = self._fill_service_price_tokens(content, contract, escape_for_paragraph=escape_for_paragraph)

        rendered = {}
        for var, value in replacements.items():
            replacement = str(value)
            if escape_for_paragraph:
                # ContractTemplate.content is trusted ReportLab paragraph markup,
                # while CRM values are plain text. Escape only the dynamic value
                # so legal names such as "T&T" render literally without allowing
                # customer data to be parsed as paragraph markup.
                # A value's own "---" prints as written; the full-template
                # layout must not read it as a page-break marker.
                replacement = literal_hyphens(paragraph_text(replacement))
            rendered[var] = replacement
        # One pass: a value that itself contains "{{variable}}" text prints as
        # written instead of being filled in again.
        if escape_for_paragraph:
            content = fill_template_values(content, rendered)
        else:
            content = re.sub('|'.join(map(re.escape, rendered)), lambda match: rendered[match.group(0)], content)

        # Existing Hilton template text places the numeric variable before a
        # literal plural noun. Correct the one-zone grammar without changing
        # any commercial value or legal wording.
        content = re.sub(r'\b1\s+music\s+zones\b', '1 music zone', content, flags=re.IGNORECASE)

        # Note: contract.payment_terms is an internal CRM field (e.g., "Net 30", "Due on Receipt")
        # used for tracking/invoicing — it should NOT be appended to contract PDF text.
        # The payment clause text already contains the full terms.

        return content

    def _generate_zones_text(self, contract, zones):
        """Generate zones as HTML text for inline template substitution"""
        company = contract.company
        zone_lines = []
        for idx, zone in enumerate(zones, 1):
            zone_lines.append(f"Zone {idx}: {zone.name}")
        return "<br/>".join(zone_lines) if zone_lines else ""

    def _build_zones_table(self, contract, zones=None):
        """Build a styled zones Table flowable for PDF insertion.
        Prefers service_locations (new simple model), falls back to legacy Zone objects.
        Service locations print in saved order (see _build_service_locations_table);
        legacy Zone objects are still grouped by platform (Soundtrack / Beat Breeze)."""
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import Table, TableStyle, Paragraph
        from reportlab.lib.styles import ParagraphStyle

        # Check for new service_locations first
        service_locs = contract.service_locations.all()
        if service_locs.exists():
            return self._build_service_locations_table(contract, service_locs)

        # Legacy path: use Zone objects
        if zones is None or not zones.exists():
            return None

        company = contract.company
        has_pricing = contract.show_zone_pricing_detail and contract.price_per_zone

        # Style for property name (enables word-wrap for long names)
        prop_style = ParagraphStyle('ZoneProp', fontName='DejaVuSans', fontSize=9, textColor=colors.HexColor('#424242'))

        # Build header
        zone_header = ['Property', 'Service', 'Zone']
        if has_pricing:
            zone_header.append('Price/Zone')

        # Group zones by platform (Soundtrack first, then Beat Breeze)
        zone_list = list(zones)
        soundtrack_zones = [z for z in zone_list if z.platform == 'soundtrack']
        beatbreeze_zones = [z for z in zone_list if z.platform == 'beatbreeze']

        platform_labels = {'soundtrack': 'Soundtrack', 'beatbreeze': 'Beat Breeze'}

        # Build data rows grouped by platform
        zone_data = [zone_header]
        row_idx = 0
        service_spans = []  # Track (start_row, end_row) for Service column merging

        for platform_zones, platform_key in [
            (soundtrack_zones, 'soundtrack'),
            (beatbreeze_zones, 'beatbreeze'),
        ]:
            if not platform_zones:
                continue
            group_start = row_idx + 1  # +1 for header row
            for idx, zone in enumerate(platform_zones, 1):
                property_name = Paragraph(
                    paragraph_text(contract.property_name or company.name),
                    prop_style,
                ) if row_idx == 0 else ''
                service_name = platform_labels[platform_key] if idx == 1 else ''
                row = [property_name, service_name, f"Zone {idx}: {str(zone)}"]
                if has_pricing:
                    row.append(f"{contract.currency} {contract.price_per_zone:,.2f}")
                zone_data.append(row)
                row_idx += 1
            group_end = row_idx  # Last data row index (1-based for table)
            if len(platform_zones) > 1:
                service_spans.append((group_start, group_end))

        zone_count = row_idx

        # Set column widths
        if has_pricing:
            zone_col_widths = [1.7*inch, 1.2*inch, 1.8*inch, 1.7*inch]
        else:
            zone_col_widths = [2.0*inch, 1.3*inch, 2.2*inch]

        zone_table = Table(zone_data, colWidths=zone_col_widths)

        # Style the table
        zone_style_list = [
            # Header row - orange accent
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#FFA500')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 9),
            # Data rows
            ('FONT', (0, 1), (-1, -1), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 1), (-1, -1), colors.HexColor('#424242')),
            ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#fafafa')),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e0e0e0')),
        ]

        # Merge Property cells across all data rows
        if zone_count > 1:
            zone_style_list.append(('SPAN', (0, 1), (0, zone_count)))
            zone_style_list.append(('VALIGN', (0, 1), (0, zone_count), 'MIDDLE'))

        # Merge Service cells per platform group
        for start, end in service_spans:
            zone_style_list.append(('SPAN', (1, start), (1, end)))
            zone_style_list.append(('VALIGN', (1, start), (1, end), 'MIDDLE'))

        zone_table.setStyle(TableStyle(zone_style_list))
        return zone_table

    def _canonical_product_label(self, name):
        """Royalty-free tier is canonically 'Beat Breeze' (retire 'License Inclusive Music'/'LIM')."""
        if name and name.strip().lower() in ('license inclusive music', 'license inclusive music (lim)', 'lim', 'beatbreeze', 'beat breeze'):
            return 'Beat Breeze'
        return name

    def _participation_products_price_description(self, contract, zones):
        """Return the Section 8 service label for Hilton participation PDFs."""
        service_locs = contract.service_locations.all()
        if service_locs.exists():
            loc_list = list(service_locs)
            grouped_counts = {}
            custom_labels = {}
            for loc in loc_list:
                platform = loc.platform
                zone_names = [name.strip() for name in str(loc.location_name).splitlines() if name.strip()]
                grouped_counts[platform] = grouped_counts.get(platform, 0) + (len(zone_names) or 1)
                if platform == 'custom' and loc.custom_service_name:
                    custom_labels[platform] = self._canonical_product_label(loc.custom_service_name)
        else:
            zone_list = list(zones) if zones.exists() else []
            platforms = {zone.platform for zone in zone_list}
            grouped_counts = {platform: len([zone for zone in zone_list if zone.platform == platform]) for platform in platforms}
            custom_labels = {}

        platforms = {platform for platform, count in grouped_counts.items() if count}
        zone_count = sum(grouped_counts.values())

        if platforms == {'beatbreeze'}:
            service_name = 'Beat Breeze Services'
        elif platforms == {'custom'} and service_locs.exists():
            custom_name = custom_labels.get('custom', '')
            label = self._canonical_product_label(custom_name) or 'Custom Music Services'
            service_name = label if label.lower().endswith('services') else f'{label} Services'
        elif len(platforms) > 1:
            labels = {
                'soundtrack': 'Soundtrack Your Brand Services',
                'beatbreeze': 'Beat Breeze Services',
            }
            parts = []
            for platform in ('soundtrack', 'beatbreeze'):
                count = grouped_counts.get(platform, 0)
                if count:
                    parts.append(f'{labels[platform]} - {count} Zone(s)')
            for platform in sorted(platforms - {'soundtrack', 'beatbreeze'}):
                label = custom_labels.get(platform) or 'Custom Music Services'
                service_name = label if label.lower().endswith('services') else f'{label} Services'
                parts.append(f'{service_name} - {grouped_counts[platform]} Zone(s)')
            return '; '.join(parts)
        else:
            service_name = 'Music Streaming Services'

        zone_label = zone_count if zone_count else 'All'
        return f'{service_name} - {zone_label} Zone(s)'

    def _service_price_per_zone(self, contract, platform):
        """This contract's per-zone price for one service, as printed text.

        Uses the same rule as the Price/Zone column of the zones table
        (_service_location_price_label): a row's own price wins, a row without
        one (null) takes the contract's price_per_zone, and a zero price is a
        zone included at no charge. Contracts without service-location rows
        use their legacy zones at price_per_zone.

        Returns None when the contract has no zone of this service, or none
        with a known price; the template's own text is used then.
        """
        locations = list(contract.service_locations.all())
        if locations:
            prices = [
                loc.price if loc.price is not None else contract.price_per_zone
                for loc in locations if loc.platform == platform
            ]
        else:
            prices = [contract.price_per_zone for zone in _document_zones(contract) if zone.platform == platform]
        prices = [Decimal(str(price)) for price in prices if price is not None]
        if not prices:
            return None
        charged = sorted({price for price in prices if price > 0})
        if not charged:
            return 'Included'
        return ' / '.join(f"{contract.currency} {price:,.2f}" for price in charged)

    def _fill_service_price_tokens(self, content, contract, *, escape_for_paragraph=True):
        """Fill {{soundtrack_price_per_zone}} and {{beatbreeze_price_per_zone}}.

        Optional "|text" after the name is template markup printed when the
        contract has no zone of that service (a price list option the client
        did not take), e.g. "{{soundtrack_price_per_zone|THB 14,000.00}}".
        """
        def fill(match):
            price = self._service_price_per_zone(contract, match.group(1))
            if price is None:
                return (match.group(2) or '').strip()
            return paragraph_text(price) if escape_for_paragraph else price
        return SERVICE_PRICE_TOKEN.sub(fill, content)

    @staticmethod
    def _service_location_price_label(contract, loc):
        """Price/Zone cell for one service-location row.

        A row's own price wins whenever it is stored, including 0: a zero-price
        row is a zone included at no charge and prints "Included", the label the
        quotation uses for complimentary items. Only a row with no price of its
        own (null) falls back to the contract's price_per_zone, so the printed
        rows add up to the same total the contract pricing check uses
        (services/contract_service_locations.py).
        """
        if loc.price is None:
            zone_price = contract.price_per_zone
            return f"{contract.currency} {zone_price:,.2f}" if zone_price else ''
        if loc.price == 0:
            return 'Included'
        return f"{contract.currency} {loc.price:,.2f}"

    def _build_service_locations_table(self, contract, service_locations):
        """Build zones table from ContractServiceLocation records (new simple model).
        Rows follow the saved sort order, with the Service cell merged only across
        adjacent rows of the same service. Uses warm BMAsia design palette.
        Supports pagination for large zone counts."""
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import Table, TableStyle, Paragraph
        from reportlab.lib.styles import ParagraphStyle

        # Warm design palette (matching quotation PDF)
        ACCENT = '#E8910C'
        CARD_BG = '#FFF8F0'
        TEXT_DARK = '#3A3A3A'
        GRID_COLOR = '#E8E0D8'

        company = contract.company
        prop_style = ParagraphStyle('ZoneProp', fontName='DejaVuSans', fontSize=9, textColor=colors.HexColor(TEXT_DARK))

        platform_labels = {'soundtrack': 'Soundtrack Your Brand', 'beatbreeze': 'Beat Breeze'}

        def location_zone_names(loc):
            return [name.strip() for name in str(loc.location_name).splitlines() if name.strip()]

        loc_list = list(service_locations)
        has_pricing = contract.show_zone_pricing_detail and (
            any(loc.price for loc in loc_list) or contract.price_per_zone
        )

        zone_header = ['Property', 'Service', 'Zone']
        if has_pricing:
            zone_header.append('Price/Zone')
        # Rows print in their saved order and the zone numbers follow the rows.
        # Each row's Service cell names its own service; adjacent rows of the
        # same service share one merged cell. Rows that share a sort_order keep
        # the former grouping (Soundtrack, Beat Breeze, then custom products in
        # order of first appearance), so a contract saved without distinct
        # positions prints as before.
        def service_group(loc):
            if loc.platform in platform_labels:
                return loc.platform, platform_labels[loc.platform]
            if loc.platform == 'custom':
                name = self._canonical_product_label(loc.custom_service_name) or 'Custom'
                return ('custom', name), paragraph_text(name)
            return None  # unknown platform: not listed, as before

        grouped_locs = [(loc, service_group(loc)) for loc in loc_list]
        grouped_locs = [(loc, group) for loc, group in grouped_locs if group is not None]
        tie_rank = {'soundtrack': 0, 'beatbreeze': 1}
        for _loc, (group_key, _markup) in grouped_locs:
            tie_rank.setdefault(group_key, len(tie_rank))

        def saved_position(indexed):
            index, (loc, (group_key, _markup)) = indexed
            return (getattr(loc, 'sort_order', 0) or 0, tie_rank[group_key], index)

        ordered_locs = [item for _index, item in sorted(enumerate(grouped_locs), key=saved_position)]

        zone_data = [zone_header]
        row_idx = 0
        service_spans = []
        run_key = None
        run_start = None

        for loc, (group_key, service_markup) in ordered_locs:
            zone_names = location_zone_names(loc)
            if not zone_names:
                continue
            if group_key != run_key:
                if run_key is not None and row_idx > run_start:
                    service_spans.append((run_start, row_idx))
                run_key = group_key
                run_start = row_idx + 1
                service_name = Paragraph(service_markup, prop_style)
            else:
                service_name = ''
            for zone_name in zone_names:
                row_idx += 1
                property_name = Paragraph(
                    paragraph_text(contract.property_name or company.name),
                    prop_style,
                ) if row_idx == 1 else ''
                zone_label = Paragraph(paragraph_text(f"Zone {row_idx}: {zone_name}"), prop_style)
                row = [property_name, service_name, zone_label]
                if has_pricing:
                    row.append(self._service_location_price_label(contract, loc))
                zone_data.append(row)
                service_name = ''
        if run_key is not None and row_idx > run_start:
            service_spans.append((run_start, row_idx))

        zone_count = row_idx
        if has_pricing:
            zone_col_widths = [1.7*inch, 1.2*inch, 1.8*inch, 1.7*inch]
        else:
            zone_col_widths = [2.0*inch, 1.3*inch, 2.2*inch]

        # For large tables (>15 zones), enable page splitting with repeated header
        repeat_rows = 1 if zone_count > 15 else 0
        zone_table = Table(zone_data, colWidths=zone_col_widths, repeatRows=repeat_rows)

        zone_style_list = [
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(ACCENT)),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 9),
            ('FONT', (0, 1), (-1, -1), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 1), (-1, -1), colors.HexColor(TEXT_DARK)),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor(GRID_COLOR)),
        ]

        # Alternating warm row backgrounds
        for i in range(1, zone_count + 1):
            bg = colors.white if i % 2 == 1 else colors.HexColor(CARD_BG)
            zone_style_list.append(('BACKGROUND', (0, i), (-1, i), bg))

        # Only merge Property/Service cells for small tables (≤15 zones)
        # Large tables need to split across pages — spans prevent splitting
        if zone_count <= 15:
            if zone_count > 1:
                zone_style_list.append(('SPAN', (0, 1), (0, zone_count)))
                zone_style_list.append(('VALIGN', (0, 1), (0, zone_count), 'MIDDLE'))
            for start, end in service_spans:
                zone_style_list.append(('SPAN', (1, start), (1, end)))
                zone_style_list.append(('VALIGN', (1, start), (1, end), 'MIDDLE'))
        else:
            # For large tables: show property name only on first row, service on first of each group
            # No spans — allows natural page breaking
            pass

        zone_table.setStyle(TableStyle(zone_style_list))

        # Prevent internal table splits for small zone counts
        if zone_count <= 15:
            from reportlab.platypus import KeepTogether
            return KeepTogether([zone_table])
        return zone_table

    @staticmethod
    def _is_hilton_witness_layout_eligible(contract):
        """Limit the opt-in execution layout to maintained Hilton sources and template 11."""
        template = getattr(contract, 'preamble_template', None)
        if not template:
            return False
        template_id = getattr(template, 'pk', None)
        if template_id is None:
            template_id = getattr(template, 'id', None)
        template_name = (getattr(template, 'name', '') or '').strip().casefold()
        return (
            ContractViewSet._is_hilton_full_template(contract)
            or str(template_id) == '11'
            or template_name == 'hilton thailand'
        )

    @staticmethod
    def _hilton_witness_layout_has_stored_signer_data(contract):
        direct = (
            getattr(contract, 'customer_signatory_name', '') or '',
            getattr(contract, 'customer_signatory_title', '') or '',
        )
        if any(str(value).strip() for value in direct):
            return True
        for signatory in getattr(contract, 'additional_customer_signatories', None) or []:
            if isinstance(signatory, dict) and any(
                str(value).strip() for value in signatory.values() if value is not None
            ):
                return True
        return False

    def _build_signature_blocks_table(self, contract, billing_entity, entity_name,
                                      *, layout='signature_blocks'):
        """Build an explicit template-selected signature layout."""
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import Table, TableStyle, Paragraph, Spacer, Image
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.enums import TA_CENTER
        from django.conf import settings
        from datetime import datetime
        import os
        from xml.sax.saxutils import escape

        company = contract.company

        # Text styles for signature blocks
        sig_line_style = ParagraphStyle('SigLine', alignment=TA_CENTER, fontSize=10)
        sig_name_style = ParagraphStyle('SigName', alignment=TA_CENTER, fontSize=11, fontName='DejaVuSans-Bold')
        sig_title_style = ParagraphStyle('SigTitle', alignment=TA_CENTER, fontSize=10)
        sig_company_style = ParagraphStyle('SigCompany', alignment=TA_CENTER, fontSize=10, fontName='DejaVuSans-Bold')
        sig_date_style = ParagraphStyle('SigDate', alignment=TA_CENTER, fontSize=9)

        # Get signatory info
        bmasia_signatory = contract.bmasia_signatory_name or 'Chris Andrews'
        bmasia_title = contract.bmasia_signatory_title or 'Director'
        bmasia_date = business_today().strftime('%d %B %Y')
        default_customer_entity = customer_legal_entity_name(company)

        def clean_text(value, fallback=''):
            value = fallback if value in (None, '') else value
            return escape(str(value))

        if layout == 'signature_blocks_hotel_2_witness_4':
            if not self._is_hilton_witness_layout_eligible(contract):
                raise ValueError(
                    'The Hilton two-signer witness layout is only available to an approved Hilton HPA source.'
                )
            if self._hilton_witness_layout_has_stored_signer_data(contract):
                raise ValueError(
                    'The Hilton two-signer witness layout cannot replace stored customer signatory authority.'
                )

            # The explicit token chooses this layout.  All hotel signer and
            # witness fields remain blank; the renderer never invents authority
            # or execution data.
            def execution_block(label, lines):
                content = [Paragraph(f'<b>{clean_text(label)}</b>', sig_company_style)]
                content.append(Spacer(1, 0.18 * inch))
                content.append(Paragraph('_' * 35, sig_line_style))
                for text, style in lines:
                    content.append(Paragraph(clean_text(text), style))
                return Table([[item] for item in content], colWidths=[3.25 * inch],
                             hAlign='LEFT', splitByRow=0)

            supplier = execution_block(entity_name, [
                (bmasia_signatory, sig_name_style),
                (bmasia_title, sig_title_style),
                ('Date: _________________', sig_date_style),
            ])
            hotel_entity = default_customer_entity
            hotel_one = execution_block(hotel_entity, [
                ('Authorized Signatory', sig_name_style),
                ('Name: ____________________________', sig_title_style),
                ('Title: _____________________________', sig_title_style),
                ('Date: _________________', sig_date_style),
            ])
            hotel_two = execution_block(hotel_entity, [
                ('Authorized Signatory', sig_name_style),
                ('Name: ____________________________', sig_title_style),
                ('Title: _____________________________', sig_title_style),
                ('Date: _________________', sig_date_style),
            ])
            witnesses = [execution_block('Witness', [
                ('Name: ____________________________', sig_name_style),
                ('Date: _________________', sig_date_style),
            ]) for _ in range(4)]
            signature_table = Table(
                [[supplier, ''], [hotel_one, hotel_two],
                 [witnesses[0], witnesses[1]], [witnesses[2], witnesses[3]]],
                colWidths=[3.4 * inch, 3.4 * inch], hAlign='LEFT', splitByRow=0,
            )
            signature_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 5),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ]))
            signature_table._bmasia_signature_pairs = True
            return signature_table
        if layout != 'signature_blocks':
            raise ValueError('Unsupported contract signature layout.')

        def normalize_customer_signatory(signatory):
            signatory = signatory or {}
            entity = (
                signatory.get('legal_entity_name') or
                signatory.get('entity_name') or
                signatory.get('entity') or
                signatory.get('company_name') or
                default_customer_entity
            )
            poa = (
                signatory.get('poa') or
                signatory.get('poa_reference') or
                signatory.get('power_of_attorney') or
                signatory.get('authority')
            )
            return {
                'name': signatory.get('name') or 'Authorized Representative',
                'title': signatory.get('title') or 'Authorized Representative',
                'role': signatory.get('role') or '',
                'entity': entity,
                'poa': poa,
            }

        customer_signatories = [
            normalize_customer_signatory({
                'name': contract.customer_signatory_name,
                'title': contract.customer_signatory_title,
            })
        ]
        additional_signatories = contract.additional_customer_signatories or []
        for signatory in additional_signatories:
            if isinstance(signatory, dict) and any(signatory.get(key) for key in (
                'name', 'title', 'legal_entity_name', 'entity_name', 'entity', 'company_name',
                'poa', 'poa_reference', 'power_of_attorney', 'authority', 'role',
            )):
                customer_signatories.append(normalize_customer_signatory(signatory))

        # Supplier execution artwork is always added manually. Never embed
        # Chris Andrews' signature image or a BMAsia stamp in any contract.
        signature_img = None
        stamp_img = None

        # === BMAsia signature block (left column) ===
        bmasia_sig_content = []

        # Signature + stamp side by side
        if signature_img or stamp_img:
            sig_stamp_data = [[signature_img or '', stamp_img or '']]
            sig_stamp_table = Table(sig_stamp_data, colWidths=[2.8*inch, 1.6*inch])
            sig_stamp_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
                ('BOTTOMPADDING', (0, 0), (-1, -1), -35),  # Adjusted to bring signature closer to line
                ('LEFTPADDING', (0, 0), (0, 0), 140),  # Shift signature right to center over line
            ]))
            bmasia_sig_content.append(sig_stamp_table)

        bmasia_sig_content.append(Paragraph('_' * 35, sig_line_style))
        bmasia_sig_content.append(Paragraph(f"<b>{clean_text(bmasia_signatory)}</b>", sig_name_style))
        bmasia_sig_content.append(Paragraph(clean_text(bmasia_title), sig_title_style))
        bmasia_sig_content.append(Paragraph(f"<b>{clean_text(entity_name)}</b>", sig_company_style))
        bmasia_sig_content.append(Spacer(1, 0.1*inch))
        bmasia_sig_content.append(Paragraph(f'Date: <u>{bmasia_date}</u>', sig_date_style))

        # === Customer signature block (right column) ===
        customer_sig_content = []

        for index, signatory in enumerate(customer_signatories):
            if index == 0:
                customer_sig_content.append(Spacer(1, 1.15*inch))  # Space for signature (tuned to align with BMAsia sig line)
            else:
                customer_sig_content.append(Spacer(1, 0.3*inch))
                customer_sig_content.append(Spacer(1, 0.6*inch))  # Space for signature
            customer_sig_content.append(Paragraph('_' * 35, sig_line_style))
            if signatory['role'].strip().casefold() == 'witness':
                customer_sig_content.append(Paragraph('<b>WITNESS</b>', sig_title_style))
            customer_sig_content.append(Paragraph(f"<b>{clean_text(signatory['name'])}</b>", sig_name_style))
            customer_sig_content.append(Paragraph(clean_text(signatory['title']), sig_title_style))
            customer_sig_content.append(Paragraph(f"<b>{clean_text(signatory['entity'])}</b>", sig_company_style))
            if signatory.get('poa'):
                customer_sig_content.append(Paragraph(f"POA: {clean_text(signatory['poa'])}", sig_date_style))
            customer_sig_content.append(Spacer(1, 0.1*inch))
            customer_sig_content.append(Paragraph('Date: _________________', sig_date_style))

        # Build two-column table
        bmasia_cell = Table([[item] for item in bmasia_sig_content], colWidths=[3.4*inch])
        bmasia_cell.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))
        customer_cell = Table([[item] for item in customer_sig_content], colWidths=[3.4*inch])
        customer_cell.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))

        signature_table = Table([[bmasia_cell, customer_cell]], colWidths=[3.45*inch, 3.45*inch])
        signature_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ]))

        if self._is_hilton_full_template(contract) and not self._contract_v2_enabled(contract):
            # Corporate-native documents bypass the v2 page renderer, but must
            # still use its shared, geometry-tested signing area. Preserve the
            # source artwork and every signer/authority/date field verbatim.
            from reportlab.lib.pagesizes import letter
            from crm_app.commercial_pdf import document_styles
            from crm_app.contract_pdf_v2 import _signature_table
            # Native principal terms use one-inch side margins and the default
            # six-point frame padding on either side.
            signing_width = letter[0] - 2 * inch - 12
            aligned = _signature_table(signature_table, signing_width, document_styles())
            if aligned is not None:
                return aligned
        return signature_table

    def _format_company_address(self, company):
        """Format company address as single line (for contract preambles etc.)"""
        if not company:
            return ''
        parts = [company.address_line1, company.address_line2, company.city,
                 company.state, company.postal_code]
        if company.country and company.country != 'Other':
            parts.append(company.country)
        return ', '.join(filter(None, parts))

    def _generate_principal_terms_pdf(self, contract, *, document_title='Principal terms'):
        """Generate Principal Terms PDF for standard contracts"""
        from crm_app.services.contract_player_boxes import contract_player_box_variant_error
        player_box_error = contract_player_box_variant_error(contract)
        if player_box_error:
            return Response({
                'error': player_box_error,
                'code': 'PLAYER_BOX_VARIANT_INVALID',
            }, status=status.HTTP_409_CONFLICT)
        from crm_app.contract_pdf_v2 import full_template_source, ContractTailoringClarification
        try:
            full_template_source(contract)
        except ContractTailoringClarification as exc:
            return Response(exc.payload(), status=422)
        # This guard belongs in the generator, not only the public API action:
        # Rene and other internal review flows call the renderer directly.
        # Stored/previously issued ContractDocument files are never modified.
        if self._is_hilton_full_template(contract):
            blockers = self._hilton_template_pdf_blockers(contract)
            if blockers:
                return self._hilton_template_blocked_response(contract, blockers)
            if document_title == 'Principal terms':
                document_title = 'Hotel participation agreement'

        from reportlab.lib.pagesizes import letter, A4
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image, HRFlowable, KeepTogether, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.enums import TA_LEFT, TA_RIGHT, TA_CENTER
        from io import BytesIO
        from django.conf import settings
        import os

        company = contract.company

        # Get entity-specific details based on billing_entity
        billing_entity = effective_billing_entity(contract)
        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            entity_name = 'BMAsia (Thailand) Co., Ltd.'
            entity_address = '725 S-Metro Building, Suite 144, Level 20, Sukhumvit Road, Klongtan Nuea Watthana, Bangkok 10110, Thailand'
            entity_phone = '+66 2153 3520'
            entity_tax = '0105548025073'
            entity_bank = 'TMBThanachart Bank, Thonglor Soi 17 Branch'
            entity_swift = 'TMBKTHBK'
            entity_account = '916-1-00579-9'
            payment_terms_default = 'by bank transfer on a net received, paid in full basis, with no offset to BMA\'s TMB-Thanachart Bank, Bangkok, Thailand due immediately on invoicing to activate the music subscription. All outbound and inbound bank transfer fees are borne by the Client in remitting payments as invoiced less Withholding Tax required by Thai Law.'
        else:  # BMAsia Limited (Hong Kong)
            entity_name = 'BMAsia Limited'
            entity_address = '22nd Floor, Tai Yau Building, 181 Johnston Road, Wanchai, Hong Kong'
            entity_phone = '+66 2153 3520'
            entity_tax = None
            entity_bank = 'HSBC, HK'
            entity_swift = 'HSBCHKHHHKH'
            entity_account = '808-021570-838'
            payment_terms_default = 'by bank transfer on a net received, paid in full basis, with no offset to BMA\'s HSBC Bank, Hong Kong due immediately as invoiced to activate the music subscription. All Bank transfer fees, and all taxes are borne by the Client in remitting payments as invoiced.'

        # Create PDF buffer
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=0.4*inch, bottomMargin=0.75*inch)

        # Footer callback — draws at fixed bottom position on every page (warm design)
        def draw_contract_footer(canvas_obj, doc_obj):
            canvas_obj.saveState()
            page_width = letter[0]
            canvas_obj.setStrokeColor(colors.HexColor('#E8E0D8'))
            canvas_obj.setLineWidth(0.5)
            canvas_obj.line(doc_obj.leftMargin, 0.65*inch, page_width - doc_obj.rightMargin, 0.65*inch)
            canvas_obj.setFont('DejaVuSans-Bold', 7)
            canvas_obj.setFillColor(colors.HexColor('#888888'))
            canvas_obj.drawCentredString(page_width / 2, 0.48*inch, f"{entity_name}  ·  Wherever Music Matters")
            canvas_obj.setFont('DejaVuSans', 7)
            canvas_obj.drawCentredString(page_width / 2, 0.35*inch, f"{entity_address} | Phone: {entity_phone}")
            if self._is_hilton_full_template(contract):
                canvas_obj.drawRightString(page_width - doc_obj.rightMargin, 0.48*inch, f"Page {doc_obj.page}")
            canvas_obj.restoreState()

        # Container for PDF elements
        elements = []
        styles = getSampleStyleSheet()
        _unicode_base_fonts(styles)

        # Custom styles — warm BMAsia design (matching quotation PDF)
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=24,
            textColor=colors.HexColor('#3A3A3A'),
            spaceAfter=12,
            fontName='DejaVuSans-Bold'
        )

        heading_style = ParagraphStyle(
            'CustomHeading',
            parent=styles['Heading2'],
            fontSize=12,
            textColor=colors.HexColor('#3A3A3A'),
            spaceAfter=8,
            spaceBefore=8,
            fontName='DejaVuSans-Bold'
        )

        body_style = ParagraphStyle(
            'CustomBody',
            parent=styles['Normal'],
            fontSize=10,
            textColor=colors.HexColor('#3A3A3A'),
            # The full Hilton legal body has long explicit-break sections.
            # A half-point tighter baseline keeps its final support line off
            # an otherwise empty page without shrinking the text or clauses.
            leading=13.5 if self._is_hilton_full_template(contract) else 14
        )

        small_style = ParagraphStyle(
            'SmallText',
            parent=styles['Normal'],
            fontSize=8,
            textColor=colors.HexColor('#888888'),
            leading=11
        )

        # Clause styles for numbered sections
        clause_style = ParagraphStyle(
            'ClauseStyle',
            parent=styles['Normal'],
            fontSize=10,
            textColor=colors.HexColor('#3A3A3A'),
            leading=14,
            leftIndent=0,
            spaceBefore=8,
            spaceAfter=8
        )

        bullet_style = ParagraphStyle(
            'BulletStyle',
            parent=styles['Normal'],
            fontSize=10,
            textColor=colors.HexColor('#424242'),
            leading=14,
            leftIndent=20,
            bulletIndent=10
        )

        # Header - BMAsia Logo (properly sized with aspect ratio preserved)
        logo_path = os.path.join(settings.BASE_DIR, 'crm_app', 'static', 'crm_app', 'images', 'bmasia_logo.png')
        try:
            if os.path.exists(logo_path):
                logo = Image(logo_path, width=160, height=64, kind='proportional')
                logo.hAlign = 'LEFT'
                elements.append(logo)
            else:
                # Fallback to text if logo not found
                elements.append(Paragraph("BM ASIA", title_style))
        except Exception:
            # Fallback to text if image loading fails
            elements.append(Paragraph("BM ASIA", title_style))

        # Deep amber accent line
        elements.append(Spacer(1, 0.1*inch))
        elements.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor('#E8910C'), spaceBefore=0, spaceAfter=0))
        elements.append(Spacer(1, 0.15*inch))

        # Contract title with deep amber color + tagline
        contract_title_style = ParagraphStyle(
            'ContractTitle',
            parent=styles['Heading1'],
            fontSize=22,
            textColor=colors.HexColor('#E8910C'),
            spaceAfter=4,
            alignment=TA_CENTER,
            fontName='DejaVuSans-Bold'
        )
        tagline_style = ParagraphStyle(
            'Tagline',
            parent=styles['Normal'],
            fontSize=8,
            textColor=colors.HexColor('#888888'),
            alignment=TA_CENTER,
            spaceAfter=16,
            fontName='DejaVuSans'
        )
        elements.append(Paragraph("PRINCIPAL TERMS", contract_title_style))
        elements.append(Paragraph("Wherever Music Matters", tagline_style))

        # Document metadata table (modern grid layout)
        # Use Paragraph for Validity to allow text wrapping within the cell
        validity_style = ParagraphStyle(
            'ValidityCell',
            parent=styles['Normal'],
            fontSize=10,
            fontName='DejaVuSans',
            textColor=colors.HexColor('#3A3A3A'),
            alignment=TA_CENTER,
            leading=13,
        )
        validity_text = Paragraph(
            f"{contract.start_date.strftime('%b %d, %Y')}<br/>to {contract.end_date.strftime('%b %d, %Y')}",
            validity_style
        )
        # FIX 2026-05-05 (Lyra, refined): suppress entire Contract Number column on Draft renders.
        # Original safety-net showed "(Pending finalization)" which Nikki flagged as looking
        # unfinished/unprofessional even on internal preview (HGI Darwin 20:55 BKK feedback).
        # New behavior:
        #   - Draft (pre-flip): hide Contract Number column entirely → 2-column table (Date / Validity)
        #   - Sent/Active/Renewed/Expired: show full 3-column table with real contract_number
        # Real contract number gets assigned on Draft→Sent flip via models.Contract.save() — the
        # canonical fire sequence renders AFTER the flip, so customer-facing PDFs always show the
        # real number. This is the internal-preview polish for pre-flip renders.
        is_draft_number = contract.contract_number and contract.contract_number.startswith('DRAFT-')
        if is_draft_number:
            metadata_data = [
                ['Date', 'Validity'],
                [contract.start_date.strftime('%b %d, %Y'),
                 validity_text]
            ]
            metadata_table = Table(metadata_data, colWidths=[2.5*inch, 4.4*inch])
        else:
            metadata_data = [
                ['Contract Number', 'Date', 'Validity'],
                [contract.contract_number,
                 contract.start_date.strftime('%b %d, %Y'),
                 validity_text]
            ]
            metadata_table = Table(metadata_data, colWidths=[2.2*inch, 1.8*inch, 2.9*inch])
        metadata_table.setStyle(TableStyle([
            # Header row — deep amber
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#E8910C')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 10),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
            ('TOPPADDING', (0, 0), (-1, 0), 10),

            # Data row
            ('FONT', (0, 1), (-1, 1), 'DejaVuSans', 10),
            ('TEXTCOLOR', (0, 1), (-1, 1), colors.HexColor('#3A3A3A')),
            ('ALIGN', (0, 1), (-1, 1), 'CENTER'),
            ('TOPPADDING', (0, 1), (-1, 1), 10),
            ('BOTTOMPADDING', (0, 1), (-1, 1), 10),

            # Grid — warm gray
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E8E0D8')),
        ]))
        elements.append(metadata_table)
        elements.append(Spacer(1, 0.25*inch))

        # Two-column From/Bill To section with warm card styling
        from_header_style = ParagraphStyle(
            'FromHeader',
            parent=styles['Normal'],
            fontSize=8,
            textColor=colors.HexColor('#888888'),
            spaceAfter=4,
            fontName='DejaVuSans-Bold'
        )

        from_content_style = ParagraphStyle(
            'FromContent',
            parent=styles['Normal'],
            fontSize=10,
            leading=14,
            textColor=colors.HexColor('#3A3A3A'),
        )

        # Create card-style FROM section
        from_content = Paragraph(f"""
            <b>{entity_name}</b><br/>
            {entity_address.replace(', ', '<br/>')}<br/>
            Phone: {entity_phone}
            {f"<br/>Tax No.: {entity_tax}" if entity_tax else ""}
        """, from_content_style)

        from_card_data = [
            [Paragraph('FROM', from_header_style)],
            [from_content]
        ]
        from_card = Table(from_card_data, colWidths=[3.3*inch])
        from_card.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#FFF8F0')),
            ('TOPPADDING', (0, 0), (-1, 0), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 0),
            ('TOPPADDING', (0, 1), (-1, 1), 4),
            ('BOTTOMPADDING', (0, 1), (-1, 1), 12),
            # Deep amber accent line under header
            ('LINEBELOW', (0, 0), (-1, 0), 2, colors.HexColor('#E8910C')),
        ]))

        # Create card-style BILL TO section. Values are plain CRM text, while
        # Paragraph parses XML-like markup; preserve only our explicit line
        # breaks and escape every dynamic line at this boundary.
        bill_to_name = paragraph_text(customer_legal_entity_name(company))
        bill_to_address = paragraph_address_multiline(company)
        bill_to_content = Paragraph(f"""
            <b>{bill_to_name}</b><br/>
            {bill_to_address}
        """, from_content_style)

        bill_card_data = [
            [Paragraph('BILL TO', from_header_style)],
            [bill_to_content]
        ]
        bill_card = Table(bill_card_data, colWidths=[3.3*inch])
        bill_card.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#FFF8F0')),
            ('TOPPADDING', (0, 0), (-1, 0), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 0),
            ('TOPPADDING', (0, 1), (-1, 1), 4),
            ('BOTTOMPADDING', (0, 1), (-1, 1), 12),
            # Deep amber accent line under header
            ('LINEBELOW', (0, 0), (-1, 0), 2, colors.HexColor('#E8910C')),
        ]))

        # Combine into two-column layout
        from_bill_table = Table([[from_card, bill_card]], colWidths=[3.45*inch, 3.45*inch])
        from_bill_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))
        elements.append(from_bill_table)
        elements.append(Spacer(1, 0.25*inch))

        body_start = len(elements)

        # Check if we have a full template (skip hardcoded clauses)
        if contract.preamble_template:
            # FULL TEMPLATE MODE: Template contains complete contract text
            # Skip all hardcoded clauses and render only template content
            from crm_app.contract_pdf_v2 import (
                ContractTailoringClarification, markup_as_text, tailored_template_content,
            )
            try:
                source_content, full_body_override = full_template_source(contract)
                template_source = tailored_template_content(
                    contract, self._substitute_template_variables(
                        source_content, contract, escape_for_paragraph=False))
            except ContractTailoringClarification as exc:
                return Response(exc.payload(), status=422)
            # The body is markup by design. Guard it once before the layout
            # splits it at the zones table, the signature blocks, page-break
            # markers and the zones heading; the values filled in above are
            # already escaped.
            body_field = 'Contract.preamble_custom' if full_body_override else 'ContractTemplate.content'
            body_record = getattr(contract if full_body_override else contract.preamble_template, 'pk', None)
            template_source = stored_markup(
                template_source, field=body_field, record=body_record, pieces=self._template_layout_pieces,
            )

            def layout_paragraph(content, style):
                """One laid-out part of the guarded body.

                A cut the guard cannot foresee (a filled value that turns a line
                into the zones heading, a hand-built signature segment) can
                still leave a part whose tags do not pair up; it prints as text
                instead of stopping the PDF.
                """
                try:
                    return Paragraph(content, style)
                except Exception:
                    logger.warning('Contract PDF: %s on record %s has formatting tags that do not pair up in '
                                   'one laid-out part; printed as plain text.', body_field, body_record)
                    return Paragraph(markup_as_text(content), style)
            template_content = re.sub(
                r'\{\{\s*zones_table\s*\}\}',
                '{{zones_table}}',
                template_source,
            )
            from crm_app.contract_signature_layouts import (
                HILTON_TWO_SIGNERS_FOUR_WITNESSES,
                SIGNATURE_LAYOUT_TOKEN_PATTERN,
            )
            uses_hilton_witness_layout = bool(re.search(
                r'\{\{\s*' + HILTON_TWO_SIGNERS_FOUR_WITNESSES + r'\s*\}\}',
                template_content,
            ))
            if uses_hilton_witness_layout and not self._is_hilton_witness_layout_eligible(contract):
                return Response({
                    'error': 'The requested signature layout is reserved for an approved Hilton HPA source.',
                    'code': 'UNSUPPORTED_SIGNATURE_LAYOUT',
                }, status=422)
            if uses_hilton_witness_layout and self._hilton_witness_layout_has_stored_signer_data(contract):
                return Response({
                    'error': 'The blank Hilton witness layout cannot replace stored customer signatory authority.',
                    'code': 'HILTON_WITNESS_LAYOUT_SIGNER_DATA_CONFLICT',
                }, status=409)
            zones = _document_zones(contract)
            has_locations = contract.service_locations.exists() or zones.exists()

            # Helper to render paragraph content, splitting on '---' for page breaks
            def render_paragraph(content):
                """Render content as paragraph(s), inserting PageBreak on '---' separators."""
                import re as _re_pb
                from reportlab.platypus import PageBreak as PB
                separator_pattern = r'(?:<br/>)*\s*(?:<b>)?---(?:</b>)?\s*(?:<br/>)*'
                if _re_pb.search(separator_pattern, content):
                    section_parts = _re_pb.split(separator_pattern, content)
                    while section_parts and not section_parts[-1].strip():
                        section_parts.pop()
                    for i, section in enumerate(section_parts):
                        if i:
                            elements.append(PB())
                        if section.strip():
                            elements.append(layout_paragraph(section.strip(), body_style))
                            elements.append(Spacer(1, 0.2*inch))
                else:
                    elements.append(layout_paragraph(content, body_style))
                    elements.append(Spacer(1, 0.2*inch))

            # Helper function to render template segments with special variable handling
            def render_segment(segment):
                """Recursively render template segment, handling special variables.
                Finds whichever special variable appears FIRST and processes up to that point."""
                import re as _re
                from crm_app.contract_signature_layouts import SIGNATURE_LAYOUT_TOKEN_PATTERN

                # Find positions of all special variables
                zones_pos = segment.find('{{zones_table}}')
                sig_match = _re.search(SIGNATURE_LAYOUT_TOKEN_PATTERN, segment)
                sig_pos = sig_match.start() if sig_match else -1

                # If both exist, process whichever comes FIRST
                # If signature_blocks comes before zones_table, handle it first
                if sig_pos >= 0 and (zones_pos < 0 or sig_pos < zones_pos):
                    # Process {{signature_blocks}} first
                    before_sig = segment[:sig_pos]
                    after_sig = segment[sig_match.end():]
                    before = self._substitute_template_variables(before_sig, contract)
                    before = before.rstrip()
                    while before.endswith('<br/>') or before.endswith('<br />'):
                        before = before[:-5].rstrip() if before.endswith('<br/>') else before[:-6].rstrip()
                    sig_table = self._build_signature_blocks_table(
                        contract, billing_entity, entity_name, layout=sig_match.group(1),
                    )
                    keep_items = []
                    if before.strip():
                        keep_items.append(layout_paragraph(before, body_style))
                    keep_items.append(sig_table)
                    elements.append(KeepTogether(keep_items))
                    elements.append(Spacer(1, 0.2*inch))
                    if after_sig.strip():
                        render_segment(after_sig)
                    return

                # Check for {{zones_table}}
                if '{{zones_table}}' in segment:
                    parts = segment.split('{{zones_table}}', 1)
                    before = self._substitute_template_variables(parts[0], contract)
                    bulk_content, heading_content, force_page_break = self._split_template_zones_preamble(before)

                    if bulk_content.strip():
                        render_paragraph(bulk_content)
                    if force_page_break:
                        if elements and isinstance(elements[-1], Spacer):
                            elements.pop()
                        elements.append(PageBreak())

                    if has_locations:
                        zone_table = self._build_zones_table(contract, zones)
                        if zone_table:
                            loc_count = self._template_zone_count(contract)
                            if loc_count <= 15:
                                kt_list = []
                                if heading_content.strip():
                                    heading_style = body_style.clone('section_heading', spaceAfter=6)
                                    kt_list.append(layout_paragraph(heading_content, heading_style))
                                kt_list.append(zone_table)
                                kt_list.append(Spacer(1, 0.15*inch))
                                elements.append(KeepTogether(kt_list))
                            else:
                                if heading_content.strip():
                                    elements.append(layout_paragraph(heading_content, body_style))
                                elements.append(zone_table)
                                elements.append(Spacer(1, 0.15*inch))
                        elif heading_content.strip():
                            elements.append(layout_paragraph(heading_content, body_style))
                    elif heading_content.strip():
                        elements.append(layout_paragraph(heading_content, body_style))

                    # Process content after {{zones_table}} (may contain other special vars)
                    if len(parts) > 1 and parts[1].strip():
                        render_segment(parts[1])
                    return

                # Check for an approved signature layout token.
                import re as _re
                from crm_app.contract_signature_layouts import SIGNATURE_LAYOUT_TOKEN_PATTERN
                sig_match = _re.search(SIGNATURE_LAYOUT_TOKEN_PATTERN, segment)
                if sig_match:
                    before_sig = segment[:sig_match.start()]
                    after_sig = segment[sig_match.end():]
                    # Render content before signature blocks
                    before = self._substitute_template_variables(before_sig, contract)
                    before = before.rstrip()
                    while before.endswith('<br/>') or before.endswith('<br />'):
                        before = before[:-5].rstrip() if before.endswith('<br/>') else before[:-6].rstrip()
                    # Build signature table — keep heading with signature block
                    sig_table = self._build_signature_blocks_table(
                        contract, billing_entity, entity_name, layout=sig_match.group(1),
                    )
                    if before.strip():
                        keep_style = body_style.clone('keep_sig_heading', keepWithNext=True, spaceAfter=6)
                        elements.append(layout_paragraph(before, keep_style))
                    elements.append(KeepTogether([sig_table]))
                    elements.append(Spacer(1, 0.2*inch))
                    # Process content after {{signature_blocks}}
                    if after_sig.strip():
                        render_segment(after_sig)
                    return

                # No special variables — render as paragraph(s) with page break support
                content = self._substitute_template_variables(segment, contract)
                if content.strip():
                    render_paragraph(content)

            # Render the template content (handles all special variables)
            render_segment(template_content)

            # If locations exist but {{zones_table}} wasn't in template, append at end
            if has_locations and '{{zones_table}}' not in template_content:
                zone_table = self._build_zones_table(contract, zones)
                if zone_table:
                    elements.append(Paragraph("<b>Locations for provision of services:</b>", clause_style))
                    elements.append(zone_table)
                    elements.append(Spacer(1, 0.2*inch))

            # Template mode: Skip Additional Terms and Signatures
            # (template already contains complete contract with signatures)
            # Footer is drawn via canvas callback — no flowable footer needed

            # A trailing spacer or page-break can otherwise create a footer-only
            # final page when the final legal paragraph exactly fills a page.
            while elements and isinstance(elements[-1], (Spacer, PageBreak)):
                elements.pop()

            # Build PDF and return early
            if self._contract_v2_enabled(contract):
                return self._contract_v2_response(contract, elements[body_start:], document_title)
            doc.build(elements, onFirstPage=draw_contract_footer, onLaterPages=draw_contract_footer)
            pdf_data = buffer.getvalue()
            buffer.close()

            response = HttpResponse(pdf_data, content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="Contract_{contract.contract_number}.pdf"'

            self.log_action('VIEW', contract, {
                'action': 'PDF generated and downloaded (template mode)',
                'contract_number': contract.contract_number,
                'status': contract.status
            })

            return response

        else:
            # NO TEMPLATE: Use default preamble and hardcoded clause structure
            if contract.preamble_custom:
                # Stored wording is markup by design here (it replaces the
                # default preamble, including its <b> and <br/>).
                preamble_text = stored_markup(
                    contract.preamble_custom, field='Contract.preamble_custom', record=contract.pk)
            else:
                # FIX 2026-05-05 (Lyra): product-aware Whereas clause.
                # SYB contracts → "BMA is a certified legal reseller of Soundtrack Your Brand (SYB)..."
                # BB/LIM contracts → "BMA provides License Inclusive Music (LIM)..." (BB is BMAsia's own product, no SYB-licensing reference).
                # Detection mirrors the Section 5 product-aware logic (commit 7509b06).
                _svc_locs = contract.service_locations.all()
                _platforms = {loc.platform for loc in _svc_locs} if _svc_locs.exists() else {'soundtrack'}

                if _platforms == {'custom'} or _platforms == {'beatbreeze'} or _platforms == {'custom', 'beatbreeze'}:
                    # BB / LIM only — BMAsia's own product, not SYB-licensing
                    whereas_clause = "<b>Whereas</b> BMA provides Beat Breeze, its own background-music service, together with music design and management services to hospitality and commercial clients."
                else:
                    # SYB or mixed — keep the original SYB-reseller framing
                    whereas_clause = "<b>Whereas</b> BMA is a certified legal reseller of Soundtrack Your Brand (SYB) and provides music design and management services to hospitality and commercial clients."

                # Default preamble
                preamble_text = f"""
This agreement is made on {contract.start_date.strftime('%d %B %Y') if contract.start_date else '[date]'} between:<br/><br/>
<b>{entity_name}</b>, with registered address at {entity_address} (BMA),<br/><br/>
and<br/><br/>
<b>{paragraph_text(customer_legal_entity_name(company))}</b>, with registered address at {paragraph_text(self._format_company_address(company))} (Client).<br/><br/>
(Together "The Parties")<br/><br/>
{whereas_clause}
                """

            # Substitute template variables
            preamble_text = self._substitute_template_variables(preamble_text, contract)
            elements.append(Paragraph(preamble_text, body_style))
            elements.append(Spacer(1, 0.2*inch))

            # NUMBERED CLAUSES STRUCTURE (only when no template)
            clause_num = 1
            additional_terms_text, placed_terms = split_clause_placements(contract.custom_terms)

            # Clause 1: Agreement Structure
            elements.append(Paragraph(
                f"<b>{clause_num}.</b> These principal terms and the standard terms &amp; conditions comprise together the entire agreement between the parties.",
                clause_style
            ))
            clause_num += 1

            # Clause 2: Locations for provision of services (Zones)
            zones = _document_zones(contract)
            zone_table = self._build_zones_table(contract, zones)
            if zone_table:
                heading_para = Paragraph(
                    f"<b>{clause_num}.</b> Locations for provision of services:",
                    clause_style
                )
                # Keep heading + table together to prevent page-break orphaning
                loc_count = contract.service_locations.count() or (zones.count() if zones else 0)
                if loc_count <= 15:
                    elements.append(KeepTogether([heading_para, zone_table, Spacer(1, 0.15*inch)]))
                else:
                    elements.append(heading_para)
                    elements.append(zone_table)
                clause_num += 1
            else:
                elements.append(Paragraph(
                    f"<b>{clause_num}.</b> Locations for provision of services: As specified in attached schedule.",
                    clause_style
                ))
                clause_num += 1

            # Clause 3: Commencement Date
            elements.append(Paragraph(
                f"<b>{clause_num}.</b> Commencement Date: {contract.start_date.strftime('%d %B %Y') if contract.start_date else '[Date]'}"
                f"{clause_addition_markup(placed_terms, 'commencement', record=contract.pk)}",
                clause_style
            ))
            clause_num += 1

            # Clause 4: Duration
            if contract.start_date and contract.end_date:
                duration_text = _format_duration(contract.start_date, contract.end_date)
                duration_prefix = f'{duration_text} ' if duration_text else ''
                elements.append(Paragraph(
                    f"<b>{clause_num}.</b> Duration: {duration_prefix}from {contract.start_date.strftime('%d %B %Y')} to {contract.end_date.strftime('%d %B %Y')}"
                    f"{clause_addition_markup(placed_terms, 'duration', record=contract.pk)}",
                    clause_style
                ))
            else:
                elements.append(Paragraph(
                    f"<b>{clause_num}.</b> Duration: As specified in schedule"
                    f"{clause_addition_markup(placed_terms, 'duration', record=contract.pk)}",
                    clause_style
                ))
            clause_num += 1

            # Clause 5: Service Packages
            elements.append(Paragraph(
                f"<b>{clause_num}.</b> Service Packages - Music Design &amp; Management",
                clause_style
            ))

            # Build service items list
            service_items_list = []

            # Add M2M service items
            for item in contract.service_items.all():
                service_items_list.append(f"• {paragraph_text(item.name)}")
                if item.description:
                    service_items_list.append(f"  {paragraph_text(item.description)}")

            # Add custom service items from JSON
            if contract.custom_service_items:
                for item in contract.custom_service_items:
                    if isinstance(item, dict):
                        service_items_list.append(f"• {paragraph_text(item.get('name', ''))}")
                        if item.get('description'):
                            service_items_list.append(f"  {paragraph_text(item.get('description', ''))}")

            # If no service items, add default — product-aware (SYB vs Beat Breeze vs Custom/LIM/MP3)
            # FIX 2026-05-05 (Lyra): platform-detection now handles 'custom' explicitly. Custom-product locations
            # (LIM, MP3, etc — see ContractServiceLocation.custom_service_name) get the LIM-style bullet set
            # which emphasizes content-lease + management instead of SYB cloud-platform features.
            if not service_items_list:
                svc_locs = contract.service_locations.all()
                platforms = {loc.platform for loc in svc_locs} if svc_locs.exists() else {'soundtrack'}

                # If ALL locations are custom products (LIM/MP3/etc), use the LIM-style bullets
                if platforms == {'custom'}:
                    # Get a representative custom product name for the first bullet
                    first_custom = next((loc.custom_service_name for loc in svc_locs if loc.platform == 'custom' and loc.custom_service_name), 'Beat Breeze')
                    # Use only the part before any em-dash for cleaner display
                    custom_label = self._canonical_product_label(first_custom.split('—')[0].split('-')[0].strip()) or 'Beat Breeze'
                    service_items_list = [
                        f"• Curation and content lease for the {paragraph_text(custom_label)} package",
                        "• Monthly refresh of music content",
                        "• Music design tailored to property brief",
                        "• Special event playlists as needed",
                        "• First Line Technical Support",
                    ]
                else:
                    # SYB or Beat Breeze (or mixed) — keep cloud-platform-style bullets
                    is_beatbreeze = 'beatbreeze' in platforms and 'soundtrack' not in platforms
                    platform_name = "Beat Breeze" if is_beatbreeze else "SYB"
                    service_items_list = [
                        f"• Assistance to design playlists and schedules on the {platform_name} platform",
                        "• Remote on-line activation assistance",
                        "• Monthly refresh of music content",
                        "• Special event playlists as needed",
                        "• First Line Technical Support",
                    ]

            if contract.service_type == 'beat_breeze_yearly_with_players':
                service_items_list.append("• Player box equipment — charged as itemized below")

            # Add pricing if available
            if contract.show_zone_pricing_detail and contract.price_per_zone:
                vat_text = f" + {float(contract.tax_rate):.0f}% VAT" if contract.tax_rate and float(contract.tax_rate) > 0 else ""
                # "per year" only for annual/multi-year terms. A sub-annual bridge (e.g. a 6-month
                # contract priced per zone FOR THE TERM) must NOT say "per year" — a client could read
                # the term price as an annual rate. Annual / multi-year / date-less: unchanged.
                _dur_m = 0
                if contract.start_date and contract.end_date:
                    _dur_m = ((contract.end_date.year - contract.start_date.year) * 12 +
                              (contract.end_date.month - contract.start_date.month) +
                              (1 if contract.end_date.day > contract.start_date.day else 0))
                _per = "" if (_is_one_time_billing(contract) or (contract.start_date and contract.end_date and _dur_m < 12)) else " per year"
                service_items_list.append(f"• <b>Price:</b> {contract.currency} {contract.price_per_zone:,.2f} per zone{_per}{vat_text}")

            for item_text in service_items_list:
                elements.append(Paragraph(item_text, bullet_style))

            clause_num += 1

            # Clause 6: Total Cost
            tax_rate = float(contract.tax_rate) if contract.tax_rate is not None else 0.0
            total_before_tax = float(contract.value) if contract.value else 0.0
            tax_amount = float(contract.tax_amount) if contract.tax_amount is not None else total_before_tax * (tax_rate / 100)
            total_with_tax = total_before_tax + tax_amount

            # Determine if multi-year for "per year" labeling
            is_multi_year = False
            contract_duration_months = 0
            if contract.start_date and contract.end_date:
                contract_duration_months = _duration_months(contract.start_date, contract.end_date)
                is_multi_year = contract_duration_months > 12

            # Check if contract has line items for detailed breakdown
            contract_line_items = list(contract.line_items.all()) if hasattr(contract, 'line_items') else []
            tax_label = ('Tax' if len({li.tax_rate for li in contract_line_items}) > 1
                         else f'{tax_rate:g}% VAT')
            line_items_cover_full_term = _contract_line_items_cover_full_term(
                contract, contract_duration_months, contract_line_items)
            per_year_label = " per year" if is_multi_year and not line_items_cover_full_term else ""

            if contract_line_items:
                # Line items breakdown
                elements.append(Paragraph(
                    f"<b>{clause_num}. Total cost{per_year_label}:</b>",
                    clause_style
                ))
                for li in contract_line_items:
                    qty = int(li.quantity) if li.quantity == int(li.quantity) else li.quantity
                    li_total = float(li.line_total)
                    elements.append(Paragraph(
                        f"&nbsp;&nbsp;&nbsp;&nbsp;• {qty}× {paragraph_text(li.product_service)} @ {contract.currency} {float(li.unit_price):,.2f} = {contract.currency} {li_total:,.2f}",
                        clause_style
                    ))
                vat_text = f" + {tax_label} ({contract.currency} {tax_amount:,.2f}) = <b>{contract.currency} {total_with_tax:,.2f}{per_year_label}</b>" if tax_amount > 0 else ""
                elements.append(Paragraph(
                    f"&nbsp;&nbsp;&nbsp;&nbsp;Subtotal: {contract.currency} {total_before_tax:,.2f}{vat_text}",
                    clause_style
                ))
            else:
                # Legacy: flat value with zone count (prefer service_locations over ContractZones)
                zone_count = contract.service_locations.count() or _document_zone_count(contract)
                if tax_rate > 0:
                    cost_text = f"<b>{clause_num}.</b> Total cost{per_year_label}: {contract.currency} {total_before_tax:,.2f} for {zone_count} zone{'s' if zone_count != 1 else ''} + {tax_rate:.0f}% VAT ({contract.currency} {tax_amount:,.2f}) = <b>{contract.currency} {total_with_tax:,.2f}{per_year_label}</b>"
                else:
                    cost_text = f"<b>{clause_num}.</b> Total cost{per_year_label}: <b>{contract.currency} {total_before_tax:,.2f}</b> for {zone_count} zone{'s' if zone_count != 1 else ''}"
                elements.append(Paragraph(cost_text, clause_style))

            # Total Contract Value for multi-year deals
            if is_multi_year:
                tcv = _contract_total_contract_value(
                    total_with_tax, contract_duration_months, contract, contract_line_items)
                duration_label = _format_duration(contract.start_date, contract.end_date)
                duration_suffix = f' ({duration_label})' if duration_label else ''
                elements.append(Paragraph(
                    f"&nbsp;&nbsp;&nbsp;&nbsp;<b>Total Contract Value{duration_suffix}:</b> {contract.currency} {tcv:,.2f}",
                    clause_style
                ))

            clause_num += 1

            # Clause 7: Terms of Payment. Stored payment wording and template
            # content are markup by design; their variables are escaped below.
            if contract.payment_custom:
                payment_text = stored_markup(
                    contract.payment_custom, field='Contract.payment_custom', record=contract.pk)
            elif contract.payment_template:
                payment_text = stored_markup(
                    contract.payment_template.content, field='ContractTemplate.content',
                    record=contract.payment_template.pk)
            else:
                payment_text = payment_terms_default

            payment_text = self._substitute_template_variables(payment_text, contract)
            elements.append(Paragraph(
                f"<b>{clause_num}.</b> Terms of payment: {payment_text}"
                f"{clause_addition_markup(placed_terms, 'payment', record=contract.pk)}",
                clause_style
            ))
            payment_schedule = optional_clause_paragraph(
                'Payment schedule', getattr(contract, 'payment_schedule', ''), clause_style,
            )
            if payment_schedule is not None:
                elements.append(payment_schedule)
            clause_num += 1

            # Bank Details (sub-section under payment) - styled card
            elements.append(Spacer(1, 0.1*inch))

            bank_header_style = ParagraphStyle(
                'BankHeader',
                parent=styles['Normal'],
                fontSize=8,
                textColor=colors.HexColor('#888888'),
                spaceAfter=4,
                fontName='DejaVuSans-Bold'
            )

            bank_content_style = ParagraphStyle(
                'BankContent',
                parent=styles['Normal'],
                fontSize=9,
                leading=13,
                textColor=colors.HexColor('#333333'),
            )

            # Create styled bank details card (adjusted widths to fit page)
            # FIX 2026-05-05 (Lyra): wrap cell content in Paragraph so long bank names
            # (e.g. "TMBThanachart Bank, Thonglor Soi 17 Branch") wrap to multiple lines
            # instead of overflowing into adjacent SWIFT/Account columns. Plain strings
            # in ReportLab Table cells DON'T wrap; Paragraph objects DO.
            bank_cell_style = ParagraphStyle(
                'BankCell',
                fontName='DejaVuSans',
                fontSize=8,
                textColor=colors.HexColor('#333333'),
                leading=10,
            )
            bank_data = [
                ['Beneficiary', 'Bank', 'SWIFT', 'Account No.'],
                [
                    Paragraph(entity_name, bank_cell_style),
                    Paragraph(entity_bank, bank_cell_style),
                    Paragraph(entity_swift, bank_cell_style),
                    Paragraph(entity_account, bank_cell_style),
                ]
            ]

            # Total width ~6.5 inches (page width minus margins) — Bank widened slightly to fit common BMA bank names on one line, SWIFT trimmed to balance
            # FIX 2026-05-29 (Lyra): SWIFT col 1.0->1.2in (Bank 2.5->2.3 to compensate) so 11-char BICs like HSBCHKHHHKH render on one line, not wrapping a lone trailing "H".
            bank_table = Table(bank_data, colWidths=[1.5*inch, 2.3*inch, 1.2*inch, 1.4*inch])
            bank_table.setStyle(TableStyle([
                # Header row - subtle gray
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f0f0f0')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.HexColor('#666666')),
                ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 8),
                ('ALIGN', (0, 0), (-1, 0), 'LEFT'),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 6),
                ('TOPPADDING', (0, 0), (-1, 0), 6),

                # Data row
                ('BACKGROUND', (0, 1), (-1, 1), colors.HexColor('#fafafa')),
                ('FONT', (0, 1), (-1, 1), 'DejaVuSans', 8),
                ('TEXTCOLOR', (0, 1), (-1, 1), colors.HexColor('#333333')),
                ('ALIGN', (0, 1), (-1, 1), 'LEFT'),
                ('TOPPADDING', (0, 1), (-1, 1), 8),
                ('BOTTOMPADDING', (0, 1), (-1, 1), 8),

                # Padding and borders - with column separators
                ('LEFTPADDING', (0, 0), (-1, -1), 6),
                ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#e0e0e0')),
                ('LINEBELOW', (0, 0), (-1, 0), 1, colors.HexColor('#FFA500')),
                ('LINEBEFORE', (1, 0), (1, -1), 0.5, colors.HexColor('#e0e0e0')),
                ('LINEBEFORE', (2, 0), (2, -1), 0.5, colors.HexColor('#e0e0e0')),
                ('LINEBEFORE', (3, 0), (3, -1), 0.5, colors.HexColor('#e0e0e0')),
            ]))
            elements.append(bank_table)
            elements.append(Spacer(1, 0.2*inch))

            # Clause 8: Activation Date
            if contract.activation_custom:
                activation_text = stored_markup(
                    contract.activation_custom, field='Contract.activation_custom', record=contract.pk)
            elif contract.activation_template:
                activation_text = stored_markup(
                    contract.activation_template.content, field='ContractTemplate.content',
                    record=contract.activation_template.pk)
            else:
                activation_text = "Music service will be activated within 3 business days of receipt of payment and completion of account setup."

            activation_text = self._substitute_template_variables(activation_text, contract)
            elements.append(Paragraph(
                f"<b>{clause_num}.</b> Activation Date: {activation_text}"
                f"{clause_addition_markup(placed_terms, 'activation', record=contract.pk)}",
                clause_style
            ))
            clause_num += 1

            # Explicit customer-facing additions remain normal agreement prose;
            # internal notes are never a source of contractual wording.
            additional_terms = optional_clause_paragraph(
                'Additional terms and conditions', additional_terms_text,
                body_style, allow_markup=True, record=contract.pk,
            )
            if additional_terms is not None:
                elements.append(additional_terms)

            # Clause 9: Contacts
            elements.append(Paragraph(
                f"<b>{clause_num}.</b> Contacts:",
                clause_style
            ))

            # BMAsia contact
            bmasia_contact = contract.bmasia_contact_name or DEFAULT_BMASIA_CONTACT_NAME
            bmasia_email = contract.bmasia_contact_email or "norbert@bmasiamusic.com"
            # The default title is Norbert's own: anyone else without a stored title prints none.
            bmasia_title = contract.bmasia_contact_title or (
                DEFAULT_BMASIA_CONTACT_TITLE
                if bmasia_contact.strip() == DEFAULT_BMASIA_CONTACT_NAME else ''
            )

            # Customer contact — fall back to company primary contact, then omit the line if still blank
            # FIX 2026-05-05 (Lyra): never print literal "[Customer Contact Name]" / "[Customer Email]" placeholders
            # to customer-facing PDF. Try contract fields → company primary contact → omit if all blank.
            customer_contact = contract.customer_contact_name
            customer_email = contract.customer_contact_email
            customer_title = contract.customer_contact_title

            if not (customer_contact and customer_email):
                # Fall back to company's primary contact
                primary = contract.company.contacts.filter(is_primary=True).first() if contract.company else None
                if primary:
                    customer_contact = customer_contact or primary.name
                    customer_email = customer_email or primary.email
                    customer_title = customer_title or primary.title

            contacts_text = f"<b>BMA:</b> {paragraph_text(bmasia_contact)}"
            if bmasia_title:
                contacts_text += f", {paragraph_text(bmasia_title)}"
            contacts_text += f"<br/>E: {paragraph_text(bmasia_email)}<br/><br/>"

            # Only print client block if we have a real contact — never leak literal placeholders
            if customer_contact and customer_email:
                contacts_text += f"<b>Client:</b> {paragraph_text(customer_contact)}"
                if customer_title:
                    contacts_text += f", {paragraph_text(customer_title)}"
                contacts_text += f"<br/>E: {paragraph_text(customer_email)}"

            elements.append(Paragraph(contacts_text, body_style))
            elements.append(Spacer(1, 0.3*inch))

        # END OF ELSE BLOCK - Hardcoded clauses only run when no template

        # The contract's status is for our own records: never print it here
        # (Norbert, 23 Dec 2026).
        elements.append(Spacer(1, 0.2*inch))

        # Signatures Section - Keep together with footer to prevent page break
        signature_elements = []

        signature_elements.append(Spacer(1, 0.3*inch))

        # Create signature table with signatory names and titles
        bmasia_signatory = contract.bmasia_signatory_name or 'Chris Andrews'
        bmasia_title = contract.bmasia_signatory_title or 'Director'
        customer_signatory = contract.customer_signatory_name or 'Authorized Representative'
        customer_title = contract.customer_signatory_title or 'Authorized Representative'

        # Supplier execution artwork is always added manually. Keep the
        # signing line and signer text, but never load a signature or stamp.
        signature_img = None
        stamp_img = None

        # Auto-fill date for BMAsia side (already signed)
        bmasia_date = business_today().strftime('%d %B %Y')

        # Text styles
        sig_line_style = ParagraphStyle('SigLine', alignment=TA_CENTER, fontSize=10)
        sig_name_style = ParagraphStyle('SigName', alignment=TA_CENTER, fontSize=11, fontName='DejaVuSans-Bold')
        sig_title_style = ParagraphStyle('SigTitle', alignment=TA_CENTER, fontSize=10)
        sig_company_style = ParagraphStyle('SigCompany', alignment=TA_CENTER, fontSize=10, fontName='DejaVuSans-Bold')
        sig_date_style = ParagraphStyle('SigDate', alignment=TA_CENTER, fontSize=9)

        # BMAsia signature block - signature and stamp side by side, overlapping line/text
        bmasia_sig_content = []

        # Row 1: Signature and stamp side by side, overlapping, signature on the line
        if signature_img or stamp_img:
            # Original sizes — stamp overlaps signature (intentional)
            sig_stamp_data = [[signature_img or '', stamp_img or '']]
            sig_stamp_table = Table(sig_stamp_data, colWidths=[2.8*inch, 1.6*inch])
            sig_stamp_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
                ('BOTTOMPADDING', (0, 0), (-1, -1), -35),  # Signature sits on the line below
                ('LEFTPADDING', (0, 0), (0, 0), 100),  # Shift signature right to center on line
                ('RIGHTPADDING', (0, 0), (0, 0), -40),  # Pull stamp left to overlap signature
            ]))
            bmasia_sig_content.append(sig_stamp_table)

        bmasia_sig_content.append(Paragraph('_' * 35, sig_line_style))
        bmasia_sig_content.append(Paragraph(f"<b>{paragraph_text(bmasia_signatory)}</b>", sig_name_style))
        bmasia_sig_content.append(Paragraph(paragraph_text(bmasia_title), sig_title_style))
        bmasia_sig_content.append(Paragraph(f"<b>{entity_name}</b>", sig_company_style))
        bmasia_sig_content.append(Spacer(1, 0.1*inch))
        bmasia_sig_content.append(Paragraph(f'Date: <u>{bmasia_date}</u>', sig_date_style))

        # Customer signature block (empty for them to sign)
        customer_sig_content = []

        # Primary customer signatory — space for their signature to match BMAsia side height
        customer_sig_content.append(Spacer(1, 0.15*inch))  # Small top padding
        customer_sig_content.append(Paragraph('_' * 35, sig_line_style))
        # Avoid showing same text twice when signatory name equals title
        customer_sig_content.append(Paragraph(f"<b>{paragraph_text(customer_signatory)}</b>", sig_name_style))
        if customer_title and customer_title != customer_signatory:
            customer_sig_content.append(Paragraph(paragraph_text(customer_title), sig_title_style))
        customer_sig_content.append(Paragraph(f"<b>{paragraph_text(customer_legal_entity_name(company))}</b>", sig_company_style))
        customer_sig_content.append(Spacer(1, 0.1*inch))
        customer_sig_content.append(Paragraph('Date: _________________', sig_date_style))

        # Additional customer signatories
        additional_signatories = contract.additional_customer_signatories or []
        for signatory in additional_signatories:
            if signatory.get('name') or signatory.get('title'):
                customer_sig_content.append(Spacer(1, 0.3*inch))  # Space between signatories
                customer_sig_content.append(Spacer(1, 0.6*inch))  # Space for signature
                customer_sig_content.append(Paragraph('_' * 35, sig_line_style))
                if str(signatory.get('role', '')).strip().casefold() == 'witness':
                    customer_sig_content.append(Paragraph('<b>WITNESS</b>', sig_title_style))
                customer_sig_content.append(Paragraph(f"<b>{paragraph_text(signatory.get('name', 'Authorized Representative'))}</b>", sig_name_style))
                customer_sig_content.append(Paragraph(paragraph_text(signatory.get('title', '')), sig_title_style))
                customer_sig_content.append(Paragraph(f"<b>{paragraph_text(customer_legal_entity_name(company))}</b>", sig_company_style))
                customer_sig_content.append(Spacer(1, 0.1*inch))
                customer_sig_content.append(Paragraph('Date: _________________', sig_date_style))

        # Create two-column table for signatures
        bmasia_cell = Table([[item] for item in bmasia_sig_content], colWidths=[3.4*inch])
        bmasia_cell.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'CENTER')]))
        customer_cell = Table([[item] for item in customer_sig_content], colWidths=[3.4*inch])
        customer_cell.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'CENTER')]))

        signature_table = Table([[bmasia_cell, customer_cell]], colWidths=[3.45*inch, 3.45*inch])
        signature_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),  # Align from bottom so text elements match
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ]))
        signature_elements.append(signature_table)

        # Keep signature section together on same page (footer drawn via canvas callback)
        elements.append(KeepTogether(signature_elements))

        # Build PDF
        if self._contract_v2_enabled(contract):
            return self._contract_v2_response(contract, elements[body_start:], document_title)
        doc.build(elements, onFirstPage=draw_contract_footer, onLaterPages=draw_contract_footer)

        # Get PDF data
        pdf_data = buffer.getvalue()
        buffer.close()

        # Create response
        response = HttpResponse(pdf_data, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="Contract_{contract.contract_number}.pdf"'

        # Log activity
        self.log_action('VIEW', contract, {
            'action': 'PDF generated and downloaded',
            'contract_number': contract.contract_number,
            'status': contract.status
        })

        return response

    def _generate_master_agreement_pdf(self, contract):
        """Generate Master Agreement PDF for corporate_master contracts"""
        blocked = self._reject_hilton_legacy_renderer(contract)
        if blocked:
            return blocked
        if contract.preamble_template:
            return self._generate_principal_terms_pdf(contract, document_title='Master service agreement')

        from reportlab.lib.pagesizes import letter
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image, HRFlowable
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.enums import TA_LEFT, TA_CENTER
        from io import BytesIO
        from django.conf import settings
        import os

        company = contract.company

        # Get entity-specific details based on billing_entity
        billing_entity = effective_billing_entity(contract)
        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            entity_name = 'BMAsia (Thailand) Co., Ltd.'
            entity_address = '725 S-Metro Building, Suite 144, Level 20, Sukhumvit Road, Klongtan Nuea Watthana, Bangkok 10110, Thailand'
            entity_phone = '+66 2153 3520'
            entity_tax = '0105548025073'
        else:  # BMAsia Limited (Hong Kong)
            entity_name = 'BMAsia Limited'
            entity_address = '22nd Floor, Tai Yau Building, 181 Johnston Road, Wanchai, Hong Kong'
            entity_phone = '+66 2153 3520'
            entity_tax = None

        # Create PDF buffer
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=0.4*inch, bottomMargin=0.75*inch)

        # Footer callback — draws at fixed bottom position on every page
        def draw_contract_footer(canvas_obj, doc_obj):
            canvas_obj.saveState()
            page_width = letter[0]
            canvas_obj.setStrokeColor(colors.HexColor('#e0e0e0'))
            canvas_obj.setLineWidth(1)
            canvas_obj.line(doc_obj.leftMargin, 0.65*inch, page_width - doc_obj.rightMargin, 0.65*inch)
            canvas_obj.setFont('DejaVuSans-Bold', 7)
            canvas_obj.setFillColor(colors.HexColor('#888888'))
            canvas_obj.drawCentredString(page_width / 2, 0.48*inch, entity_name)
            canvas_obj.setFont('DejaVuSans', 7)
            canvas_obj.drawCentredString(page_width / 2, 0.35*inch, f"{entity_address} | Phone: {entity_phone}")
            canvas_obj.restoreState()

        # Container for PDF elements
        elements = []
        styles = getSampleStyleSheet()
        _unicode_base_fonts(styles)

        # Custom styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=24,
            textColor=colors.HexColor('#424242'),
            spaceAfter=12,
            fontName='DejaVuSans-Bold'
        )

        heading_style = ParagraphStyle(
            'CustomHeading',
            parent=styles['Heading2'],
            fontSize=12,
            textColor=colors.HexColor('#424242'),
            spaceAfter=8,
            spaceBefore=8,
            fontName='DejaVuSans-Bold'
        )

        body_style = ParagraphStyle(
            'CustomBody',
            parent=styles['Normal'],
            fontSize=10,
            textColor=colors.HexColor('#424242'),
            leading=14
        )

        small_style = ParagraphStyle(
            'SmallText',
            parent=styles['Normal'],
            fontSize=8,
            textColor=colors.HexColor('#757575'),
            leading=11
        )

        # Header - BMAsia Logo
        logo_path = os.path.join(settings.BASE_DIR, 'crm_app', 'static', 'crm_app', 'images', 'bmasia_logo.png')
        try:
            if os.path.exists(logo_path):
                logo = Image(logo_path, width=160, height=64, kind='proportional')
                logo.hAlign = 'LEFT'
                elements.append(logo)
            else:
                elements.append(Paragraph("BM ASIA", title_style))
        except Exception:
            elements.append(Paragraph("BM ASIA", title_style))

        # Orange accent line
        elements.append(Spacer(1, 0.1*inch))
        elements.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor('#FFA500'), spaceBefore=0, spaceAfter=0))
        elements.append(Spacer(1, 0.2*inch))

        # Master Agreement title
        master_title_style = ParagraphStyle(
            'MasterTitle',
            parent=styles['Heading1'],
            fontSize=24,
            textColor=colors.HexColor('#FFA500'),
            spaceAfter=20,
            alignment=TA_CENTER,
            fontName='DejaVuSans-Bold'
        )
        elements.append(Paragraph("MASTER SERVICE AGREEMENT", master_title_style))

        # Document metadata
        master_validity_style = ParagraphStyle(
            'MasterValidityCell', parent=styles['Normal'], fontSize=10,
            fontName='DejaVuSans', textColor=colors.HexColor('#424242'),
            alignment=TA_CENTER, leading=13,
        )
        master_validity_text = Paragraph(
            f"{contract.start_date.strftime('%b %d, %Y')}<br/>to {contract.end_date.strftime('%b %d, %Y')}",
            master_validity_style
        )
        metadata_data = [
            ['Agreement Number', 'Date', 'Validity'],
            [contract.contract_number,
             contract.start_date.strftime('%b %d, %Y'),
             master_validity_text]
        ]

        metadata_table = Table(metadata_data, colWidths=[2.2*inch, 1.8*inch, 2.9*inch])
        metadata_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#FFA500')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 10),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
            ('TOPPADDING', (0, 0), (-1, 0), 10),
            ('FONT', (0, 1), (-1, 1), 'DejaVuSans', 10),
            ('TEXTCOLOR', (0, 1), (-1, 1), colors.HexColor('#424242')),
            ('ALIGN', (0, 1), (-1, 1), 'CENTER'),
            ('TOPPADDING', (0, 1), (-1, 1), 10),
            ('BOTTOMPADDING', (0, 1), (-1, 1), 10),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e0e0e0')),
        ]))
        elements.append(metadata_table)
        elements.append(Spacer(1, 0.2*inch))

        # Parties Section
        elements.append(Paragraph("PARTIES TO THIS AGREEMENT", heading_style))

        parties_data = [
            [Paragraph('<b>Service Provider:</b>', heading_style), Paragraph('<b>Corporate Client:</b>', heading_style)],
            [
                Paragraph(f"""
                <b>{entity_name}</b><br/>
                {entity_address.replace(', ', '<br/>')}<br/>
                Phone: {entity_phone}
                {f"<br/>Tax No.: {entity_tax}" if entity_tax else ""}
                """, body_style),
                Paragraph(f"""
                <b>{paragraph_text(customer_legal_entity_name(company))}</b><br/>
                {paragraph_address_multiline(company)}
                """, body_style)
            ]
        ]

        parties_table = Table(parties_data, colWidths=[3.45*inch, 3.45*inch])
        parties_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, 0), 0),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 6),
            ('TOPPADDING', (0, 1), (-1, 1), 6),
        ]))
        elements.append(parties_table)
        elements.append(Spacer(1, 0.2*inch))

        body_start = len(elements)

        # Agreement Overview
        elements.append(Paragraph("AGREEMENT OVERVIEW", heading_style))

        overview_text = f"<b>Service Type:</b> {contract.get_service_type_display() if contract.service_type else 'Professional Services'}<br/>"
        overview_text += f"<b>Contract Period:</b> {contract.start_date.strftime('%B %d, %Y')} to {contract.end_date.strftime('%B %d, %Y')}<br/>"
        if contract.billing_frequency:
            overview_text += f"<b>Billing Frequency:</b> {paragraph_text(contract.billing_frequency)}<br/>"
        overview_text += f"<b>Auto-Renewal:</b> {'Yes' if contract.auto_renew else 'No'}"

        elements.append(Paragraph(overview_text, body_style))
        elements.append(Spacer(1, 0.3*inch))

        # Custom Terms (if specified)
        for label, field in [('Preamble', 'preamble_custom'), ('Payment terms', 'payment_custom'),
                             ('Activation terms', 'activation_custom'), ('Payment schedule', 'payment_schedule')]:
            optional_clause = optional_clause_paragraph(
                label, getattr(contract, field, ''), body_style,
            )
            if optional_clause is not None:
                elements.append(optional_clause)
        # These formats have no numbered clauses; clause-placed wording keeps
        # its clause name as the label.
        additional_terms_text, placed_terms = split_clause_placements(contract.custom_terms)
        for clause, label in (('commencement', 'Commencement'), ('duration', 'Duration'),
                              ('payment', 'Terms of payment'), ('activation', 'Activation')):
            placed_clause = optional_clause_paragraph(
                label, placed_terms.get(clause, ''), body_style, allow_markup=True, record=contract.pk,
            )
            if placed_clause is not None:
                elements.append(placed_clause)
        additional_terms = optional_clause_paragraph(
            'Additional terms and conditions', additional_terms_text,
            body_style, allow_markup=True, record=contract.pk,
        )
        if additional_terms is not None:
            elements.append(additional_terms)

        # List of Participation Agreements
        participation_agreements = contract.participation_agreements.all()
        if participation_agreements.exists():
            elements.append(Paragraph("PARTICIPATION AGREEMENTS UNDER THIS MASTER", heading_style))

            # No status column: it is for our own records (Norbert, 23 Dec 2026).
            pa_data = [['Agreement Number', 'Venue', 'Period']]
            for pa in participation_agreements:
                pa_data.append([
                    pa.contract_number,
                    pa.company.name,
                    f"{pa.start_date.strftime('%b %Y')} - {pa.end_date.strftime('%b %Y')}"
                ])

            pa_table = Table(pa_data, colWidths=[1.7*inch, 3.4*inch, 1.8*inch])
            pa_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f5f5f5')),
                ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 10),
                ('FONT', (0, 1), (-1, -1), 'DejaVuSans', 9),
                ('TEXTCOLOR', (0, 0), (-1, -1), colors.HexColor('#424242')),
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e0e0e0')),
            ]))
            elements.append(pa_table)
            elements.append(Spacer(1, 0.3*inch))

        # Signatures Section
        elements.append(Paragraph("SIGNATURES", heading_style))
        elements.append(Spacer(1, 0.2*inch))

        bmasia_signatory = contract.bmasia_signatory_name or 'Authorized Representative'
        bmasia_title = contract.bmasia_signatory_title or 'Authorized Representative'
        customer_signatory = contract.customer_signatory_name or 'Authorized Representative'
        customer_title = contract.customer_signatory_title or 'Authorized Representative'

        signature_data = [
            ['', ''],
            ['_' * 40, '_' * 40],
            [bmasia_signatory, customer_signatory],
            [bmasia_title, customer_title],
            [entity_name, customer_legal_entity_name(company)],
            ['', ''],
            ['Date: _________________', 'Date: _________________'],
        ]

        signature_table = Table(signature_data, colWidths=[3.45*inch, 3.45*inch])
        signature_table.setStyle(TableStyle([
            ('FONT', (0, 1), (-1, 1), 'DejaVuSans', 10),
            ('FONT', (0, 2), (-1, 2), 'DejaVuSans-Bold', 11),
            ('FONT', (0, 3), (-1, 3), 'DejaVuSans', 10),
            ('FONT', (0, 4), (-1, 4), 'DejaVuSans-Bold', 10),
            ('FONT', (0, 6), (-1, 6), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.HexColor('#424242')),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ]))
        elements.append(signature_table)

        # Build PDF (footer drawn via canvas callback)
        if self._contract_v2_enabled(contract):
            return self._contract_v2_response(contract, elements[body_start:], 'Master service agreement')
        doc.build(elements, onFirstPage=draw_contract_footer, onLaterPages=draw_contract_footer)

        # Get PDF data
        pdf_data = buffer.getvalue()
        buffer.close()

        # Create response
        response = HttpResponse(pdf_data, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="Master_Agreement_{contract.contract_number}.pdf"'

        # Log activity
        self.log_action('VIEW', contract, {
            'action': 'Master Agreement PDF generated',
            'contract_number': contract.contract_number,
            'status': contract.status
        })

        return response

    def _generate_participation_agreement_pdf(self, contract):
        """Generate Participation Agreement PDF for participation contracts"""
        blocked = self._reject_hilton_legacy_renderer(contract)
        if blocked:
            return blocked

        company = contract.company

        # Check if this contract should use Hilton HPA format
        from django.core.exceptions import ObjectDoesNotExist
        pdf_template = None
        if company and company.parent_company:
            try:
                pdf_template = company.parent_company.pdf_template
            except ObjectDoesNotExist:
                # No corporate template: use the standard participation format.
                pass
        if pdf_template is not None and pdf_template.template_format == 'hilton_hpa':
            # Hilton HPA always generates combined Attachment A + Exhibit D.
            # A render error is reported, never replaced by another document.
            try:
                return self._generate_hilton_combined_pdf(contract)
            except Exception as exc:
                # Type and stage only: the error text and a traceback can
                # carry the document's wording.
                logger.error('Corporate participation PDF failed for contract %s in the combined format render (%s)',
                             contract.pk, type(exc).__name__)
                return Response({
                    'error': 'The corporate participation agreement could not be generated.',
                    'code': 'CONTRACT_PDF_RENDER_FAILED',
                }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        # Standard participation agreement format
        if contract.preamble_template:
            return self._generate_principal_terms_pdf(contract, document_title='Participation agreement')
        from reportlab.lib.pagesizes import letter
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image, HRFlowable
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.enums import TA_LEFT, TA_CENTER
        from io import BytesIO
        from django.conf import settings
        import os

        master_contract = contract.master_contract

        # Get entity-specific details based on billing_entity
        billing_entity = effective_billing_entity(contract)
        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            entity_name = 'BMAsia (Thailand) Co., Ltd.'
            entity_address = '725 S-Metro Building, Suite 144, Level 20, Sukhumvit Road, Klongtan Nuea Watthana, Bangkok 10110, Thailand'
            entity_phone = '+66 2153 3520'
            entity_tax = '0105548025073'
        else:  # BMAsia Limited (Hong Kong)
            entity_name = 'BMAsia Limited'
            entity_address = '22nd Floor, Tai Yau Building, 181 Johnston Road, Wanchai, Hong Kong'
            entity_phone = '+66 2153 3520'
            entity_tax = None

        # Create PDF buffer
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=0.4*inch, bottomMargin=0.75*inch)

        # Footer callback — draws at fixed bottom position on every page
        def draw_contract_footer(canvas_obj, doc_obj):
            canvas_obj.saveState()
            page_width = letter[0]
            canvas_obj.setStrokeColor(colors.HexColor('#e0e0e0'))
            canvas_obj.setLineWidth(1)
            canvas_obj.line(doc_obj.leftMargin, 0.65*inch, page_width - doc_obj.rightMargin, 0.65*inch)
            canvas_obj.setFont('DejaVuSans-Bold', 7)
            canvas_obj.setFillColor(colors.HexColor('#888888'))
            canvas_obj.drawCentredString(page_width / 2, 0.48*inch, entity_name)
            canvas_obj.setFont('DejaVuSans', 7)
            canvas_obj.drawCentredString(page_width / 2, 0.35*inch, f"{entity_address} | Phone: {entity_phone}")
            canvas_obj.restoreState()

        # Container for PDF elements
        elements = []
        styles = getSampleStyleSheet()
        _unicode_base_fonts(styles)

        # Custom styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=24,
            textColor=colors.HexColor('#424242'),
            spaceAfter=12,
            fontName='DejaVuSans-Bold'
        )

        heading_style = ParagraphStyle(
            'CustomHeading',
            parent=styles['Heading2'],
            fontSize=12,
            textColor=colors.HexColor('#424242'),
            spaceAfter=8,
            spaceBefore=8,
            fontName='DejaVuSans-Bold'
        )

        body_style = ParagraphStyle(
            'CustomBody',
            parent=styles['Normal'],
            fontSize=10,
            textColor=colors.HexColor('#424242'),
            leading=14
        )

        small_style = ParagraphStyle(
            'SmallText',
            parent=styles['Normal'],
            fontSize=8,
            textColor=colors.HexColor('#757575'),
            leading=11
        )

        # Header - BMAsia Logo
        logo_path = os.path.join(settings.BASE_DIR, 'crm_app', 'static', 'crm_app', 'images', 'bmasia_logo.png')
        try:
            if os.path.exists(logo_path):
                logo = Image(logo_path, width=160, height=64, kind='proportional')
                logo.hAlign = 'LEFT'
                elements.append(logo)
            else:
                elements.append(Paragraph("BM ASIA", title_style))
        except Exception:
            elements.append(Paragraph("BM ASIA", title_style))

        # Orange accent line
        elements.append(Spacer(1, 0.1*inch))
        elements.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor('#FFA500'), spaceBefore=0, spaceAfter=0))
        elements.append(Spacer(1, 0.2*inch))

        # Participation Agreement title
        participation_title_style = ParagraphStyle(
            'ParticipationTitle',
            parent=styles['Heading1'],
            fontSize=24,
            textColor=colors.HexColor('#FFA500'),
            spaceAfter=20,
            alignment=TA_CENTER,
            fontName='DejaVuSans-Bold'
        )
        elements.append(Paragraph("PARTICIPATION AGREEMENT", participation_title_style))

        # Document metadata
        participation_validity_style = ParagraphStyle(
            'ParticipationValidityCell', parent=styles['Normal'], fontSize=10,
            fontName='DejaVuSans', textColor=colors.HexColor('#424242'),
            alignment=TA_CENTER, leading=13,
        )
        participation_validity_text = Paragraph(
            f"{contract.start_date.strftime('%b %d, %Y')}<br/>to {contract.end_date.strftime('%b %d, %Y')}",
            participation_validity_style
        )
        metadata_data = [
            ['Agreement Number', 'Date', 'Validity'],
            [contract.contract_number,
             contract.start_date.strftime('%b %d, %Y'),
             participation_validity_text]
        ]

        metadata_table = Table(metadata_data, colWidths=[2.2*inch, 1.8*inch, 2.9*inch])
        metadata_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#FFA500')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 10),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
            ('TOPPADDING', (0, 0), (-1, 0), 10),
            ('FONT', (0, 1), (-1, 1), 'DejaVuSans', 10),
            ('TEXTCOLOR', (0, 1), (-1, 1), colors.HexColor('#424242')),
            ('ALIGN', (0, 1), (-1, 1), 'CENTER'),
            ('TOPPADDING', (0, 1), (-1, 1), 10),
            ('BOTTOMPADDING', (0, 1), (-1, 1), 10),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e0e0e0')),
        ]))
        elements.append(metadata_table)
        elements.append(Spacer(1, 0.2*inch))

        # Reference to Master Agreement
        body_start = len(elements)
        if master_contract:
            elements.append(Paragraph("MASTER AGREEMENT REFERENCE", heading_style))

            master_ref_text = f"""
            <b>Master Agreement Number:</b> {paragraph_text(master_contract.contract_number)}<br/>
            <b>Master Agreement Date:</b> {master_contract.start_date.strftime('%B %d, %Y')}<br/>
            <b>Corporate Parent:</b> {paragraph_text(customer_legal_entity_name(master_contract.company))}
            """
            elements.append(Paragraph(master_ref_text, body_style))
            elements.append(Spacer(1, 0.2*inch))

        # Venue Details
        venue_start = len(elements)
        elements.append(Paragraph("VENUE DETAILS", heading_style))

        venue_data = [
            [Paragraph('<b>Service Provider:</b>', heading_style), Paragraph('<b>Venue:</b>', heading_style)],
            [
                Paragraph(f"""
                <b>{entity_name}</b><br/>
                {entity_address.replace(', ', '<br/>')}<br/>
                Phone: {entity_phone}
                {f"<br/>Tax No.: {entity_tax}" if entity_tax else ""}
                """, body_style),
                Paragraph(f"""
                <b>{paragraph_text(customer_legal_entity_name(company))}</b><br/>
                {paragraph_address_multiline(company)}
                """, body_style)
            ]
        ]

        venue_table = Table(venue_data, colWidths=[3.45*inch, 3.45*inch])
        venue_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, 0), 0),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 6),
            ('TOPPADDING', (0, 1), (-1, 1), 6),
        ]))
        elements.append(venue_table)
        elements.append(Spacer(1, 0.2*inch))
        if self._contract_v2_enabled(contract):
            del elements[venue_start:]

        # Zones Covered — prefer service_locations, fall back to legacy zones
        service_locs = contract.service_locations.all()
        zones = _document_zones(contract)
        if service_locs.exists() or zones.exists():
            elements.append(Paragraph("ZONES COVERED BY THIS AGREEMENT", heading_style))

            platform_labels = {'soundtrack': 'Soundtrack', 'beatbreeze': 'Beat Breeze'}
            zone_data = [['Zone Name', 'Service', 'Status']]
            if service_locs.exists():
                for loc in service_locs:
                    zone_data.append([
                        loc.location_name,
                        platform_labels.get(loc.platform, 'N/A'),
                        'Active'
                    ])
            else:
                for zone in zones:
                    zone_data.append([
                        zone.name,
                        platform_labels.get(zone.platform, 'N/A'),
                        'Active' if zone.is_active else 'Inactive'
                    ])

            zone_table = Table(zone_data, colWidths=[3*inch, 2*inch, 1.9*inch])
            zone_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f5f5f5')),
                ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 10),
                ('FONT', (0, 1), (-1, -1), 'DejaVuSans', 10),
                ('TEXTCOLOR', (0, 0), (-1, -1), colors.HexColor('#424242')),
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e0e0e0')),
            ]))
            elements.append(zone_table)
            elements.append(Spacer(1, 0.3*inch))

        # Contract Details
        elements.append(Paragraph("AGREEMENT DETAILS", heading_style))

        # Currency symbol
        currency_symbol = currency_prefix(contract.currency)

        # Determine if multi-year for master agreement
        ma_duration_months = 0
        ma_is_multi_year = False
        if contract.start_date and contract.end_date:
            ma_duration_months = ((contract.end_date.year - contract.start_date.year) * 12 +
                                 (contract.end_date.month - contract.start_date.month))
            if contract.end_date.day > contract.start_date.day:
                ma_duration_months += 1
            ma_is_multi_year = ma_duration_months > 12

        annual_label = "Annual Value" if ma_is_multi_year else "Total Value"
        details_data = [
            ['Service Type', contract.get_service_type_display() if contract.service_type else 'Professional Services'],
            ['Contract Period', f"{contract.start_date.strftime('%B %d, %Y')} to {contract.end_date.strftime('%B %d, %Y')}"],
            [annual_label, f"{currency_symbol}{contract.value:,.2f}"],
        ]

        if ma_is_multi_year:
            years = ma_duration_months / 12
            ma_tcv = float(contract.value) * years
            duration_label = _format_duration(contract.start_date, contract.end_date)
            duration_suffix = f' ({duration_label})' if duration_label else ''
            details_data.append(['Total Contract Value', f"{currency_symbol}{ma_tcv:,.2f}{duration_suffix}"])

        if contract.monthly_value > 0:
            details_data.append(['Monthly Value', f"{currency_symbol}{contract.monthly_value:,.2f}"])

        if contract.billing_frequency:
            details_data.append(['Billing Frequency', contract.billing_frequency])

        details_table = Table(details_data, colWidths=[3.45*inch, 3.45*inch])
        details_table.setStyle(TableStyle([
            ('FONT', (0, 0), (0, -1), 'DejaVuSans-Bold', 10),
            ('FONT', (1, 0), (1, -1), 'DejaVuSans', 10),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.HexColor('#424242')),
            ('ALIGN', (0, 0), (0, -1), 'LEFT'),
            ('ALIGN', (1, 0), (1, -1), 'LEFT'),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LINEBELOW', (0, 0), (-1, -2), 0.5, colors.HexColor('#e0e0e0')),
        ]))
        elements.append(details_table)
        elements.append(Spacer(1, 0.3*inch))

        # Additional Terms — customer-facing only.
        for label, field in [('Preamble', 'preamble_custom'), ('Payment terms', 'payment_custom'),
                             ('Activation terms', 'activation_custom'), ('Payment schedule', 'payment_schedule')]:
            optional_clause = optional_clause_paragraph(
                label, getattr(contract, field, ''), body_style,
            )
            if optional_clause is not None:
                elements.append(optional_clause)
        # FIX 2026-06-07 (Vera): was rendering contract.notes (INTERNAL-ONLY — leaks import/CRM-tracking
        # context onto the customer PDF). The participation path missed the 2026-05-05 principal-terms fix;
        # use contract.custom_terms, matching _generate_principal_terms_pdf and _generate_master_agreement_pdf.
        # These formats have no numbered clauses; clause-placed wording keeps
        # its clause name as the label.
        additional_terms_text, placed_terms = split_clause_placements(contract.custom_terms)
        for clause, label in (('commencement', 'Commencement'), ('duration', 'Duration'),
                              ('payment', 'Terms of payment'), ('activation', 'Activation')):
            placed_clause = optional_clause_paragraph(
                label, placed_terms.get(clause, ''), body_style, allow_markup=True, record=contract.pk,
            )
            if placed_clause is not None:
                elements.append(placed_clause)
        additional_terms = optional_clause_paragraph(
            'Additional terms and conditions', additional_terms_text,
            body_style, allow_markup=True, record=contract.pk,
        )
        if additional_terms is not None:
            elements.append(additional_terms)

        # Signatures Section
        elements.append(Paragraph("SIGNATURES", heading_style))
        elements.append(Spacer(1, 0.2*inch))

        bmasia_signatory = contract.bmasia_signatory_name or 'Authorized Representative'
        bmasia_title = contract.bmasia_signatory_title or 'Authorized Representative'
        customer_signatory = contract.customer_signatory_name or 'Authorized Representative'
        customer_title = contract.customer_signatory_title or 'Authorized Representative'

        signature_data = [
            ['', ''],
            ['_' * 40, '_' * 40],
            [bmasia_signatory, customer_signatory],
            [bmasia_title, customer_title],
            [entity_name, customer_legal_entity_name(company)],
            ['', ''],
            ['Date: _________________', 'Date: _________________'],
        ]

        signature_table = Table(signature_data, colWidths=[3.45*inch, 3.45*inch])
        signature_table.setStyle(TableStyle([
            ('FONT', (0, 1), (-1, 1), 'DejaVuSans', 10),
            ('FONT', (0, 2), (-1, 2), 'DejaVuSans-Bold', 11),
            ('FONT', (0, 3), (-1, 3), 'DejaVuSans', 10),
            ('FONT', (0, 4), (-1, 4), 'DejaVuSans-Bold', 10),
            ('FONT', (0, 6), (-1, 6), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.HexColor('#424242')),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ]))
        elements.append(signature_table)

        # Build PDF (footer drawn via canvas callback)
        if self._contract_v2_enabled(contract):
            return self._contract_v2_response(contract, elements[body_start:], 'Participation agreement')
        doc.build(elements, onFirstPage=draw_contract_footer, onLaterPages=draw_contract_footer)

        # Get PDF data
        pdf_data = buffer.getvalue()
        buffer.close()

        # Create response
        response = HttpResponse(pdf_data, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="Participation_Agreement_{contract.contract_number}.pdf"'

        # Log activity
        self.log_action('VIEW', contract, {
            'action': 'Participation Agreement PDF generated',
            'contract_number': contract.contract_number,
            'status': contract.status,
            'master_contract': master_contract.contract_number if master_contract else None
        })

        return response

    def _generate_hilton_combined_pdf(self, contract):
        """Generate Hilton Attachment A + Exhibit D with blank signing blocks."""
        blocked = self._reject_hilton_legacy_renderer(contract)
        if blocked:
            return blocked

        from reportlab.lib.pagesizes import letter
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_JUSTIFY
        from io import BytesIO
        from django.conf import settings

        company = contract.company
        master_contract = contract.master_contract

        # Get entity-specific details based on billing_entity
        billing_entity = effective_billing_entity(contract)
        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            entity_name = 'BMAsia (Thailand) Co., Ltd.'
            entity_address = '725 S-Metro Building, Suite 144, Level 20, Sukhumvit Road, Klongtan Nuea Watthana, Bangkok 10110, Thailand'
            entity_phone = '+66 2153 3520'
            entity_tax = '0105548025073'
            entity_contact = f'Norbert Platzer, {DEFAULT_BMASIA_CONTACT_TITLE}'
            entity_contact_phone = '+66 2153 3520'
            entity_contact_email = 'norbert@bmasiamusic.com'
        else:  # BMAsia Limited (Hong Kong)
            entity_name = 'BMAsia Limited'
            entity_address = '22nd Floor, Tai Yau Building, 181 Johnston Road, Wanchai, Hong Kong'
            entity_phone = '+66 2153 3520'
            entity_tax = None
            entity_contact = f'Norbert Platzer, {DEFAULT_BMASIA_CONTACT_TITLE}'
            entity_contact_phone = '+66 2153 3520'
            entity_contact_email = 'norbert@bmasiamusic.com'

        # Get customer primary contact
        primary_contact = company.contacts.filter(contact_type='Primary').first()
        customer_contact = f"{primary_contact.name}" if primary_contact else 'Property Contact'
        customer_phone = primary_contact.phone if primary_contact and primary_contact.phone else 'N/A'
        customer_email = primary_contact.email if primary_contact and primary_contact.email else 'N/A'

        # Create PDF buffer
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=0.75*inch, bottomMargin=0.75*inch, leftMargin=0.75*inch, rightMargin=0.75*inch)

        # Container for PDF elements
        elements = []
        styles = getSampleStyleSheet()
        _unicode_base_fonts(styles)

        # ===== STYLES =====
        # Attachment A styles (larger font for scope of work)
        att_title_style = ParagraphStyle(
            'HiltonTitle',
            parent=styles['Heading1'],
            fontSize=14,
            textColor=colors.black,
            spaceAfter=6,
            spaceBefore=6,
            alignment=TA_CENTER,
            fontName='DejaVuSans-Bold'
        )

        att_heading_style = ParagraphStyle(
            'HiltonHeading',
            parent=styles['Heading2'],
            fontSize=11,
            textColor=colors.black,
            spaceAfter=6,
            spaceBefore=12,
            fontName='DejaVuSans-Bold'
        )

        att_body_style = ParagraphStyle(
            'HiltonBody',
            parent=styles['Normal'],
            fontSize=10,
            textColor=colors.black,
            leading=14,
            alignment=TA_JUSTIFY
        )

        att_table_style = ParagraphStyle(
            'HiltonTable',
            parent=styles['Normal'],
            fontSize=9,
            textColor=colors.black,
            leading=12
        )

        # Exhibit D styles (smaller font for legal terms)
        exd_title_style = ParagraphStyle(
            'ExhibitTitle',
            parent=styles['Heading1'],
            fontSize=14,
            textColor=colors.black,
            spaceAfter=12,
            spaceBefore=6,
            alignment=TA_CENTER,
            fontName='DejaVuSans-Bold'
        )

        exd_heading_style = ParagraphStyle(
            'ExhibitHeading',
            parent=styles['Heading2'],
            fontSize=10,
            textColor=colors.black,
            spaceAfter=4,
            spaceBefore=10,
            fontName='DejaVuSans-Bold'
        )

        exd_body_style = ParagraphStyle(
            'ExhibitBody',
            parent=styles['Normal'],
            fontSize=9,
            textColor=colors.black,
            leading=12,
            alignment=TA_JUSTIFY
        )

        # ========================================
        # PART 1: ATTACHMENT A - SCOPE OF WORK
        # ========================================

        # Title
        elements.append(Paragraph("ATTACHMENT A TO HPA", att_title_style))
        elements.append(Paragraph("HOTEL LEVEL PARTICIPATION AGREEMENT", att_title_style))
        elements.append(Paragraph("SCOPE OF WORK, PRODUCTS AND PRICE", att_title_style))
        elements.append(Spacer(1, 0.2*inch))

        # Info Table
        info_data = [
            [Paragraph('<b>Field</b>', att_table_style), Paragraph('<b>Details</b>', att_table_style)],
            ['Supplier', f'{entity_name}\n{entity_address}\n{entity_phone}' + (f'\nTax ID: {entity_tax}' if entity_tax else '')],
            ['Hotel', f'{customer_legal_entity_name(company)}'],
            ['Premises', f'{company.full_address if company.full_address else company.country}'],
            ['Effective Date', contract.start_date.strftime('%B %d, %Y')],
            ['Term', f'{_format_duration(contract.start_date, contract.end_date)} from {contract.start_date.strftime("%B %d, %Y")} to {contract.end_date.strftime("%B %d, %Y")}'],
            ['Primary contact at Supplier', f'{entity_contact}\n{entity_contact_phone}\n{entity_contact_email}'],
            ['Primary contact at Hotel', f'{customer_contact}\n{customer_phone}\n{customer_email}'],
        ]

        info_table = Table(info_data, colWidths=[2.2*inch, 4.3*inch])
        info_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#d9d9d9')),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 9),
            ('FONT', (0, 1), (0, -1), 'DejaVuSans-Bold', 9),
            ('FONT', (1, 1), (1, -1), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (-1, 0), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(info_table)
        elements.append(Spacer(1, 0.3*inch))

        # 1. Description of Services
        elements.append(Paragraph("1. DESCRIPTION OF THE SERVICES:", att_heading_style))
        elements.append(Spacer(1, 0.1*inch))

        # A. Products
        elements.append(Paragraph("<b>A. Products:</b> Not applicable", att_body_style))
        elements.append(Spacer(1, 0.1*inch))

        # B. Services
        services_text = """<b>B. Services:</b> Supplier will provide public space background music services to the Hotel
        as detailed in this Attachment A. The services include music streaming, playlist curation, and technical support
        for the following areas:"""
        elements.append(Paragraph(services_text, att_body_style))
        elements.append(Spacer(1, 0.1*inch))

        # Get zones and list them — prefer service_locations
        service_locs = contract.service_locations.all()
        zones = _document_zones(contract)
        if service_locs.exists():
            zone_items = []
            for idx, loc in enumerate(service_locs, 1):
                zone_items.append(f"<b>{self._number_to_roman(idx)}.</b> {paragraph_text(loc.location_name)}")
            zone_list = "<br/>".join(zone_items)
            elements.append(Paragraph(zone_list, att_body_style))
        elif zones.exists():
            zone_items = []
            for idx, zone in enumerate(zones, 1):
                zone_items.append(f"<b>{self._number_to_roman(idx)}.</b> {paragraph_text(zone.name)}")
            zone_list = "<br/>".join(zone_items)
            elements.append(Paragraph(zone_list, att_body_style))
        else:
            elements.append(Paragraph("<b>i.</b> All designated public areas as specified by Hotel", att_body_style))

        elements.append(Spacer(1, 0.2*inch))

        # 2. Equipment and Materials
        elements.append(Paragraph("2. EQUIPMENT AND MATERIALS REQUIRED:", att_heading_style))
        equipment_text = """Hotel shall provide all necessary equipment including but not limited to:
        internet connectivity, sound systems, amplifiers, and speakers in all designated areas.
        Supplier shall provide access to the music streaming platform and related digital services."""
        elements.append(Paragraph(equipment_text, att_body_style))
        elements.append(Spacer(1, 0.2*inch))

        # 3. Deliverables and Timelines
        elements.append(Paragraph("3. DELIVERABLES AND TIMELINES:", att_heading_style))

        deliverables_data = [
            [Paragraph('<b>Deliverable</b>', att_table_style), Paragraph('<b>Due Date/Milestone</b>', att_table_style)],
            ['Music Management', 'For the term of service'],
            ['Music Curation', 'Completed prior to Installation'],
            ['Music Change Request', 'Accommodated within 30 days'],
            ['Music Playlist/Online Support', 'For the term of service'],
            ['Technical Support', '24/7 availability'],
            ['Service Reports', 'Quarterly'],
        ]

        deliverables_table = Table(deliverables_data, colWidths=[3.25*inch, 3.25*inch])
        deliverables_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#d9d9d9')),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 9),
            ('FONT', (0, 1), (-1, -1), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(deliverables_table)
        elements.append(Spacer(1, 0.2*inch))

        # 4. Fees and Payments
        elements.append(Paragraph("4. FEES AND PAYMENTS:", att_heading_style))

        # Currency symbol
        currency_symbol = currency_prefix(contract.currency)

        # Calculate tax if Thailand entity
        base_value = float(contract.value)
        tax_amount = 0
        total_with_tax = base_value
        fee_period = _contract_fee_period_suffix(contract)
        fee_kind = _contract_fee_kind_text(contract)
        invoice_frequency = _contract_invoice_frequency_text(contract)
        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            tax_rate = 0.07
            tax_amount = base_value * tax_rate
            total_with_tax = base_value + tax_amount
            fees_text = f"""Hotel agrees to pay Supplier for the Services as follows:<br/><br/>
            <b>A. Fees:</b> {currency_symbol}{base_value:,.2f} {contract.currency} plus 7% VAT
            ({currency_symbol}{tax_amount:,.2f} {contract.currency}), for a total of
            {currency_symbol}{total_with_tax:,.2f} {contract.currency}{fee_period}.<br/><br/>
            <b>B. Expenses:</b> Supplier will bear the cost of licensing and all related expenses.
            Hotel shall bear no additional costs beyond the agreed {fee_kind}."""
        else:
            fees_text = f"""Hotel agrees to pay Supplier for the Services as follows:<br/><br/>
            <b>A. Fees:</b> {currency_symbol}{base_value:,.2f} {contract.currency}{fee_period}.<br/><br/>
            <b>B. Expenses:</b> Supplier will bear the cost of licensing and all related expenses.
            Hotel shall bear no additional costs beyond the agreed {fee_kind}."""

        elements.append(Paragraph(fees_text, att_body_style))
        elements.append(Spacer(1, 0.2*inch))

        # 5. Ordering and Payment Terms
        elements.append(Paragraph("5. ORDERING AND PAYMENT TERMS:", att_heading_style))
        payment_terms = paragraph_text(contract.payment_terms) if contract.payment_terms else "Payment due within 30 days of invoice date"
        payment_text = f"""Services shall commence on the Effective Date. {payment_terms}.
            Invoices will be issued {invoice_frequency} and payment shall be made via bank transfer
            to Supplier's designated account."""
        elements.append(Paragraph(payment_text, att_body_style))
        elements.append(Spacer(1, 0.2*inch))

        # Page break before next sections
        elements.append(PageBreak())

        # 6. Reports
        elements.append(Paragraph("6. REPORTS:", att_heading_style))
        reports_text = """Supplier will provide quarterly service reports detailing music usage, playlist updates,
        and any technical issues. Reports will include license numbers and compliance documentation as required by applicable law."""
        elements.append(Paragraph(reports_text, att_body_style))
        elements.append(Spacer(1, 0.2*inch))

        # 7. Warranties
        elements.append(Paragraph("7. WARRANTIES:", att_heading_style))

        # Get warranty text from CorporatePdfTemplate if available
        warranty_text = None
        warranty_record = None
        if company.parent_company:
            try:
                pdf_template = company.parent_company.pdf_template
                if pdf_template.warranty_text:
                    warranty_text = pdf_template.warranty_text
                    warranty_record = getattr(pdf_template, 'pk', None)
            except:
                pass

        if not warranty_text:
            warranty_text = """Supplier warrants that: (a) all music provided is properly licensed for commercial use
            in hospitality environments; (b) services will be provided in a professional and workmanlike manner;
            (c) Supplier has all necessary rights and licenses to provide the Services; (d) the Services will not
            infringe upon any third-party intellectual property rights; (e) Supplier will comply with all applicable
            laws and regulations in the provision of Services."""

        # Corporate clause text is markup by design.
        elements.append(Paragraph(stored_markup(
            warranty_text, field='CorporatePdfTemplate.warranty_text', record=warranty_record,
        ), att_body_style))
        elements.append(Spacer(1, 0.3*inch))

        # 8. Products & Prices (Service Breakdown)
        elements.append(Paragraph("8. PRODUCTS & PRICES:", att_heading_style))
        elements.append(Spacer(1, 0.1*inch))

        # Service breakdown table
        monthly_value = float(contract.monthly_value) if contract.monthly_value else base_value / 12

        price_data = [
            [Paragraph('<b>Service Description</b>', att_table_style),
             Paragraph('<b>Quantity</b>', att_table_style),
             Paragraph('<b>Monthly Fee</b>', att_table_style),
             Paragraph('<b>Annual Fee</b>', att_table_style)],
            [self._participation_products_price_description(contract, zones),
             '1',
             f'{currency_symbol}{monthly_value:,.2f}',
             f'{currency_symbol}{base_value:,.2f}'],
        ]

        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            price_data.append(['VAT (7%)', '', f'{currency_symbol}{(monthly_value * 0.07):,.2f}', f'{currency_symbol}{tax_amount:,.2f}'])
            price_data.append([Paragraph('<b>Total</b>', att_table_style), '',
                             Paragraph(f'<b>{currency_symbol}{(monthly_value * 1.07):,.2f}</b>', att_table_style),
                             Paragraph(f'<b>{currency_symbol}{total_with_tax:,.2f}</b>', att_table_style)])

        price_table = Table(price_data, colWidths=[2.6*inch, 1*inch, 1.5*inch, 1.4*inch])
        price_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#d9d9d9')),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 9),
            ('FONT', (0, 1), (-1, -1), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (0, -1), 'LEFT'),
            ('ALIGN', (1, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(price_table)

        # Total Contract Value for multi-year contracts
        ma_duration_months = 0
        ma_is_multi_year = False
        if contract.start_date and contract.end_date:
            ma_duration_months = ((contract.end_date.year - contract.start_date.year) * 12 +
                                 (contract.end_date.month - contract.start_date.month))
            if contract.end_date.day > contract.start_date.day:
                ma_duration_months += 1
            ma_is_multi_year = ma_duration_months > 12

        if ma_is_multi_year:
            years = ma_duration_months / 12
            ma_tcv_with_tax = total_with_tax * years
            duration_label = _format_duration(contract.start_date, contract.end_date)
            duration_suffix = f' ({duration_label})' if duration_label else ''
            elements.append(Spacer(1, 0.1*inch))
            elements.append(Paragraph(
                f"<b>Total Contract Value{duration_suffix}:</b> {currency_symbol}{ma_tcv_with_tax:,.2f}",
                att_body_style
            ))

        elements.append(Spacer(1, 0.3*inch))

        # Account Representation & Customer Service
        elements.append(Paragraph("ACCOUNT REPRESENTATION & CUSTOMER SERVICE:", att_heading_style))

        support_text = f"""<b>Primary Account Manager:</b> {entity_contact}<br/>
        <b>Email:</b> {entity_contact_email}<br/>
        <b>Phone:</b> {entity_contact_phone}<br/><br/>

        <b>Support Escalation Levels:</b><br/>
        <b>Level 1 - Technical Support:</b> Available 24/7 via email support@bmasiamusic.com<br/>
        <b>Level 2 - Account Management:</b> Available Monday-Friday 9 AM - 6 PM Bangkok Time<br/>
        <b>Level 3 - Management:</b> Escalated issues, response within 24 hours<br/><br/>

        For immediate technical assistance, contact our support team at support@bmasiamusic.com or call {entity_contact_phone}."""

        elements.append(Paragraph(support_text, att_body_style))

        # ========================================
        # PAGE BREAK BETWEEN SECTIONS
        # ========================================
        elements.append(PageBreak())

        # ========================================
        # PART 2: EXHIBIT D - LEGAL TERMS
        # ========================================

        # Title
        elements.append(Paragraph("EXHIBIT D", exd_title_style))
        elements.append(Paragraph("HOTEL PARTICIPATION AGREEMENT", exd_title_style))
        elements.append(Spacer(1, 0.2*inch))

        # Preamble
        preamble = f"""THIS HOTEL PARTICIPATION AGREEMENT (this "<b>Agreement</b>") is entered into as of
        {contract.start_date.strftime('%B %d, %Y')} (the "<b>Effective Date</b>") by and between {entity_name}
        ("<b>Supplier</b>") and {paragraph_text(customer_legal_entity_name(company))} ("<b>Hotel</b>").
        The Hotel and Supplier may be referred to herein individually as a "<b>Party</b>" and collectively as the "<b>Parties</b>"."""

        elements.append(Paragraph(preamble, exd_body_style))
        elements.append(Spacer(1, 0.15*inch))

        # Get legal terms from CorporatePdfTemplate if available
        custom_legal_terms = None
        legal_terms_record = None
        if company.parent_company:
            try:
                pdf_template = company.parent_company.pdf_template
                if pdf_template.legal_terms:
                    custom_legal_terms = pdf_template.legal_terms
                    legal_terms_record = getattr(pdf_template, 'pk', None)
            except:
                pass

        # Legal sections - use custom if provided, otherwise use defaults
        if custom_legal_terms:
            elements.append(Paragraph(stored_markup(
                custom_legal_terms, field='CorporatePdfTemplate.legal_terms', record=legal_terms_record,
            ), exd_body_style))
        else:
            # Default Hilton-style legal terms
            legal_sections = [
                ("1. DEFINITIONS", """All capitalized terms used in this Agreement shall have the meanings set forth in
                    Attachment A or as otherwise defined herein."""),

                ("2. SERVICES", """Supplier shall provide the services described in Attachment A (the "<b>Services</b>")
                    to Hotel in accordance with the terms and conditions of this Agreement. Supplier shall perform the
                    Services in a professional and workmanlike manner consistent with industry standards."""),

                ("3. TERM", f"""This Agreement shall commence on the Effective Date and continue for a period of twelve (12)
                    months (the "<b>Initial Term</b>"), unless earlier terminated in accordance with Section 17. Upon expiration
                    of the Initial Term, this Agreement shall automatically renew for successive twelve (12) month periods
                    (each a "<b>Renewal Term</b>") unless either Party provides written notice of non-renewal at least sixty (60)
                    days prior to the end of the then-current term."""),

                ("4. FEES & EXPENSES", """Hotel shall pay Supplier the fees set forth in Attachment A (the "<b>Fees</b>").
                    All Fees are exclusive of applicable taxes, which shall be Hotel's responsibility. Payment terms are
                    specified in Attachment A. Late payments shall accrue interest at the rate of 1.5% per month or the
                    maximum rate permitted by law, whichever is less."""),

                ("5. REPRESENTATIONS & WARRANTIES", """Each Party represents and warrants that: (a) it has full power and
                    authority to enter into this Agreement; (b) this Agreement constitutes a legal, valid, and binding
                    obligation; and (c) the execution and performance of this Agreement does not violate any other agreement
                    to which it is a party. Supplier further warrants that the Services will be performed in accordance
                    with the specifications set forth in Attachment A."""),

                ("6. YOUR STATUS", """Supplier is an independent contractor and nothing in this Agreement shall be construed
                    to create a partnership, joint venture, or agency relationship between the Parties. Neither Party has
                    authority to bind the other Party or to incur obligations on behalf of the other Party without prior
                    written consent."""),

                ("7. PUBLICITY", """Neither Party shall use the other Party's name, trademarks, or logos in any publicity,
                    advertising, or promotional materials without the prior written consent of the other Party, except as
                    required by law or regulation."""),

                ("8. CONFIDENTIALITY", """Each Party agrees to hold in confidence all Confidential Information disclosed by
                    the other Party and to use such information solely for purposes of performing under this Agreement.
                    "<b>Confidential Information</b>" means all non-public information disclosed by one Party to the other,
                    whether orally or in writing, that is designated as confidential or that reasonably should be understood
                    to be confidential given the nature of the information and circumstances of disclosure."""),

                ("9. PRIVACY", """Each Party shall comply with all applicable privacy and data protection laws and regulations
                    in the performance of this Agreement. Supplier shall implement appropriate technical and organizational
                    measures to protect personal data processed in connection with the Services."""),

                ("10. MARKS", """Hotel grants Supplier a limited, non-exclusive license to use Hotel's trademarks solely as
                    necessary to perform the Services. All goodwill arising from such use shall inure to the benefit of Hotel.
                    Supplier retains all rights to its trademarks and service marks."""),

                ("11. AUDIT", """Upon reasonable notice, Hotel may audit Supplier's compliance with this Agreement no more
                    than once per year during normal business hours. Supplier shall cooperate with such audits and provide
                    reasonable access to relevant records."""),

                ("12. LAWS, LICENSES AND REGULATIONS", """Each Party shall comply with all applicable federal, state, and
                    local laws, regulations, and ordinances in the performance of this Agreement. Supplier shall obtain and
                    maintain all licenses, permits, and registrations necessary to perform the Services."""),

                ("13. LIENS", """Supplier shall not permit any liens to be filed against Hotel's property in connection with
                    the performance of Services. If any lien is filed, Supplier shall cause it to be discharged within ten (10)
                    days of notice."""),

                ("14. ASSIGNMENT, SUBCONTRACTING", """Neither Party may assign this Agreement without the prior written consent
                    of the other Party, except that Supplier may assign to an affiliate or successor. Supplier may subcontract
                    portions of the Services but shall remain responsible for subcontractor performance."""),

                ("15. INDEMNIFICATION", """Each Party ("<b>Indemnifying Party</b>") shall indemnify, defend, and hold harmless
                    the other Party ("<b>Indemnified Party</b>") from and against any claims, damages, losses, liabilities,
                    costs, and expenses (including reasonable attorneys' fees) arising out of: (a) the Indemnifying Party's
                    breach of this Agreement; (b) the Indemnifying Party's negligence or willful misconduct; or (c) the
                    Indemnifying Party's violation of applicable law."""),

                ("16. INSURANCE", """Supplier shall maintain at its own expense insurance coverage including: (a) commercial
                    general liability insurance with limits of not less than $1,000,000 per occurrence; (b) workers'
                    compensation insurance as required by law; and (c) professional liability insurance with limits of not
                    less than $1,000,000 per claim. Supplier shall provide Hotel with certificates of insurance upon request."""),

                ("17. TERMINATION", """Either Party may terminate this Agreement: (a) for convenience upon sixty (60) days
                    prior written notice; (b) immediately upon written notice if the other Party materially breaches this
                    Agreement and fails to cure within thirty (30) days of notice; or (c) immediately if the other Party
                    becomes insolvent, files for bankruptcy, or makes an assignment for the benefit of creditors."""),

                ("18. POST TERMINATION OBLIGATIONS", """Upon termination or expiration of this Agreement: (a) all outstanding
                    Fees shall become immediately due and payable; (b) each Party shall return or destroy all Confidential
                    Information of the other Party; and (c) the provisions of Sections 8, 15, 16, 18, 19, and 24 shall survive."""),

                ("19. REMEDIES", """Except as expressly provided herein, the remedies provided in this Agreement are cumulative
                    and in addition to any other remedies available at law or in equity. No failure or delay in exercising any
                    right shall constitute a waiver of that right."""),

                ("20. MISCELLANEOUS", """This Agreement may be executed in counterparts, each of which shall be deemed an
                    original. Headings are for convenience only and shall not affect interpretation. If any provision is found
                    invalid or unenforceable, the remaining provisions shall remain in full force and effect."""),

                ("21. NATURE OF AGREEMENT", """This Agreement is a commercial services agreement between independent parties.
                    Nothing herein shall be construed to create any employment relationship, franchise, or fiduciary duty."""),

                ("22. NOTICES", f"""All notices under this Agreement shall be in writing and delivered by: (a) personal delivery;
                    (b) certified mail, return receipt requested; or (c) recognized overnight courier service. Notices to Supplier
                    shall be sent to: {entity_name}, {entity_address}. Notices to Hotel shall be sent to the address set forth in
                    Attachment A."""),

                ("23. MODIFICATION; ENTIRETY OF AGREEMENT", """This Agreement, including all attachments and exhibits, constitutes
                    the entire agreement between the Parties and supersedes all prior agreements and understandings, whether oral
                    or written. This Agreement may not be modified except by a written amendment signed by both Parties."""),

                ("24. GOVERNING LAW AND VENUE", """This Agreement shall be governed by and construed in accordance with the laws
                    of Thailand, without regard to conflicts of law principles. Any disputes arising under this Agreement shall be
                    subject to the exclusive jurisdiction of the courts located in Bangkok, Thailand."""),

                ("25. COUNTERPARTS", """This Agreement may be executed in one or more counterparts, each of which shall be deemed
                    an original and all of which together shall constitute one and the same instrument. Electronic signatures shall
                    have the same force and effect as original signatures."""),
            ]

            for section_title, section_text in legal_sections:
                elements.append(Paragraph(section_title, exd_heading_style))
                elements.append(Paragraph(section_text, exd_body_style))
                elements.append(Spacer(1, 0.08*inch))

        # ========================================
        # SIGNATURE SECTION (blank signing blocks for manual execution)
        # ========================================
        elements.append(Spacer(1, 0.3*inch))
        elements.append(Paragraph("IN WITNESS WHEREOF, the Parties have executed this Agreement as of the Effective Date.", exd_body_style))
        elements.append(Spacer(1, 0.3*inch))

        # Keep signer identity and authority text; execution artwork stays blank.
        signature_table = self._build_signature_blocks_table(contract, billing_entity, entity_name)
        elements.append(signature_table)

        # Corporate content may differ, but the generated document shell may
        # not. Route Hilton's legacy combined Attachment A / Exhibit D story
        # through the permanent owner-approved A4 design as well.
        if self._contract_v2_enabled(contract):
            return self._contract_v2_response(contract, elements, 'Hotel participation agreement')

        # Build PDF
        doc.build(elements)

        # Get PDF data
        pdf_data = buffer.getvalue()
        buffer.close()

        # Create response
        response = HttpResponse(pdf_data, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="Hilton_HPA_{contract.contract_number}.pdf"'

        # Log activity
        self.log_action('VIEW', contract, {
            'action': 'Hilton HPA Combined PDF generated (Attachment A + Exhibit D)',
            'contract_number': contract.contract_number,
            'format': 'hilton_hpa',
        })

        return response

    def _generate_hilton_attachment_a_pdf(self, contract):
        """Generate Hilton HPA Attachment A - Scope of Work PDF"""
        from reportlab.lib.pagesizes import letter
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_JUSTIFY
        from io import BytesIO
        from django.conf import settings

        company = contract.company
        master_contract = contract.master_contract

        # Get entity-specific details based on billing_entity
        billing_entity = effective_billing_entity(contract)
        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            entity_name = 'BMAsia (Thailand) Co., Ltd.'
            entity_address = '725 S-Metro Building, Suite 144, Level 20, Sukhumvit Road, Klongtan Nuea Watthana, Bangkok 10110, Thailand'
            entity_phone = '+66 2153 3520'
            entity_tax = '0105548025073'
            entity_contact = f'Norbert Platzer, {DEFAULT_BMASIA_CONTACT_TITLE}'
            entity_contact_phone = '+66 2153 3520'
            entity_contact_email = 'norbert@bmasiamusic.com'
        else:  # BMAsia Limited (Hong Kong)
            entity_name = 'BMAsia Limited'
            entity_address = '22nd Floor, Tai Yau Building, 181 Johnston Road, Wanchai, Hong Kong'
            entity_phone = '+66 2153 3520'
            entity_tax = None
            entity_contact = f'Norbert Platzer, {DEFAULT_BMASIA_CONTACT_TITLE}'
            entity_contact_phone = '+66 2153 3520'
            entity_contact_email = 'norbert@bmasiamusic.com'

        # Get customer primary contact
        primary_contact = company.contacts.filter(contact_type='Primary').first()
        customer_contact = f"{primary_contact.name}" if primary_contact else 'Property Contact'
        customer_phone = primary_contact.phone if primary_contact and primary_contact.phone else 'N/A'
        customer_email = primary_contact.email if primary_contact and primary_contact.email else 'N/A'

        # Create PDF buffer
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=0.75*inch, bottomMargin=0.75*inch, leftMargin=0.75*inch, rightMargin=0.75*inch)

        # Container for PDF elements
        elements = []
        styles = getSampleStyleSheet()
        _unicode_base_fonts(styles)

        # Custom styles
        title_style = ParagraphStyle(
            'HiltonTitle',
            parent=styles['Heading1'],
            fontSize=14,
            textColor=colors.black,
            spaceAfter=6,
            spaceBefore=6,
            alignment=TA_CENTER,
            fontName='DejaVuSans-Bold'
        )

        heading_style = ParagraphStyle(
            'HiltonHeading',
            parent=styles['Heading2'],
            fontSize=11,
            textColor=colors.black,
            spaceAfter=6,
            spaceBefore=12,
            fontName='DejaVuSans-Bold'
        )

        body_style = ParagraphStyle(
            'HiltonBody',
            parent=styles['Normal'],
            fontSize=10,
            textColor=colors.black,
            leading=14,
            alignment=TA_JUSTIFY
        )

        table_style = ParagraphStyle(
            'HiltonTable',
            parent=styles['Normal'],
            fontSize=9,
            textColor=colors.black,
            leading=12
        )

        # Title
        elements.append(Paragraph("ATTACHMENT A TO HPA", title_style))
        elements.append(Paragraph("HOTEL LEVEL PARTICIPATION AGREEMENT", title_style))
        elements.append(Paragraph("SCOPE OF WORK, PRODUCTS AND PRICE", title_style))
        elements.append(Spacer(1, 0.2*inch))

        # Info Table
        info_data = [
            [Paragraph('<b>Field</b>', table_style), Paragraph('<b>Details</b>', table_style)],
            ['Supplier', f'{entity_name}\n{entity_address}\n{entity_phone}' + (f'\nTax ID: {entity_tax}' if entity_tax else '')],
            ['Hotel', f'{customer_legal_entity_name(company)}'],
            ['Premises', f'{company.full_address if company.full_address else company.country}'],
            ['Effective Date', contract.start_date.strftime('%B %d, %Y')],
            ['Term', f'{_format_duration(contract.start_date, contract.end_date)} from {contract.start_date.strftime("%B %d, %Y")} to {contract.end_date.strftime("%B %d, %Y")}'],
            ['Primary contact at Supplier', f'{entity_contact}\n{entity_contact_phone}\n{entity_contact_email}'],
            ['Primary contact at Hotel', f'{customer_contact}\n{customer_phone}\n{customer_email}'],
        ]

        info_table = Table(info_data, colWidths=[2.2*inch, 4.3*inch])
        info_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#d9d9d9')),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 9),
            ('FONT', (0, 1), (0, -1), 'DejaVuSans-Bold', 9),
            ('FONT', (1, 1), (1, -1), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (-1, 0), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(info_table)
        elements.append(Spacer(1, 0.3*inch))

        # 1. Description of Services
        elements.append(Paragraph("1. DESCRIPTION OF THE SERVICES:", heading_style))
        elements.append(Spacer(1, 0.1*inch))

        # A. Products
        elements.append(Paragraph("<b>A. Products:</b> Not applicable", body_style))
        elements.append(Spacer(1, 0.1*inch))

        # B. Services
        services_text = """<b>B. Services:</b> Supplier will provide public space background music services to the Hotel
        as detailed in this Attachment A. The services include music streaming, playlist curation, and technical support
        for the following areas:"""
        elements.append(Paragraph(services_text, body_style))
        elements.append(Spacer(1, 0.1*inch))

        # Get zones and list them — prefer service_locations
        service_locs = contract.service_locations.all()
        zones = _document_zones(contract)
        if service_locs.exists():
            zone_items = []
            for idx, loc in enumerate(service_locs, 1):
                zone_items.append(f"<b>{self._number_to_roman(idx)}.</b> {loc.location_name}")
            zone_list = "<br/>".join(zone_items)
            elements.append(Paragraph(zone_list, body_style))
        elif zones.exists():
            zone_items = []
            for idx, zone in enumerate(zones, 1):
                zone_items.append(f"<b>{self._number_to_roman(idx)}.</b> {zone.name}")
            zone_list = "<br/>".join(zone_items)
            elements.append(Paragraph(zone_list, body_style))
        else:
            elements.append(Paragraph("<b>i.</b> All designated public areas as specified by Hotel", body_style))

        elements.append(Spacer(1, 0.2*inch))

        # 2. Equipment and Materials
        elements.append(Paragraph("2. EQUIPMENT AND MATERIALS REQUIRED:", heading_style))
        equipment_text = """Hotel shall provide all necessary equipment including but not limited to:
        internet connectivity, sound systems, amplifiers, and speakers in all designated areas.
        Supplier shall provide access to the music streaming platform and related digital services."""
        elements.append(Paragraph(equipment_text, body_style))
        elements.append(Spacer(1, 0.2*inch))

        # 3. Deliverables and Timelines
        elements.append(Paragraph("3. DELIVERABLES AND TIMELINES:", heading_style))

        deliverables_data = [
            [Paragraph('<b>Deliverable</b>', table_style), Paragraph('<b>Due Date/Milestone</b>', table_style)],
            ['Music Management', 'For the term of service'],
            ['Music Curation', 'Completed prior to Installation'],
            ['Music Change Request', 'Accommodated within 30 days'],
            ['Music Playlist/Online Support', 'For the term of service'],
            ['Technical Support', '24/7 availability'],
            ['Service Reports', 'Quarterly'],
        ]

        deliverables_table = Table(deliverables_data, colWidths=[3.25*inch, 3.25*inch])
        deliverables_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#d9d9d9')),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 9),
            ('FONT', (0, 1), (-1, -1), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(deliverables_table)
        elements.append(Spacer(1, 0.2*inch))

        # 4. Fees and Payments
        elements.append(Paragraph("4. FEES AND PAYMENTS:", heading_style))

        # Currency symbol
        currency_symbol = currency_prefix(contract.currency)

        # Calculate tax if Thailand entity
        base_value = float(contract.value)
        fee_period = _contract_fee_period_suffix(contract)
        fee_kind = _contract_fee_kind_text(contract)
        invoice_frequency = _contract_invoice_frequency_text(contract)
        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            tax_rate = 0.07
            tax_amount = base_value * tax_rate
            total_with_tax = base_value + tax_amount
            fees_text = f"""Hotel agrees to pay Supplier for the Services as follows:<br/><br/>
            <b>A. Fees:</b> {currency_symbol}{base_value:,.2f} {contract.currency} plus 7% VAT
            ({currency_symbol}{tax_amount:,.2f} {contract.currency}), for a total of
            {currency_symbol}{total_with_tax:,.2f} {contract.currency}{fee_period}.<br/><br/>
            <b>B. Expenses:</b> Supplier will bear the cost of licensing and all related expenses.
            Hotel shall bear no additional costs beyond the agreed {fee_kind}."""
        else:
            fees_text = f"""Hotel agrees to pay Supplier for the Services as follows:<br/><br/>
            <b>A. Fees:</b> {currency_symbol}{base_value:,.2f} {contract.currency}{fee_period}.<br/><br/>
            <b>B. Expenses:</b> Supplier will bear the cost of licensing and all related expenses.
            Hotel shall bear no additional costs beyond the agreed {fee_kind}."""

        elements.append(Paragraph(fees_text, body_style))
        elements.append(Spacer(1, 0.2*inch))

        # 5. Ordering and Payment Terms
        elements.append(Paragraph("5. ORDERING AND PAYMENT TERMS:", heading_style))
        payment_terms = contract.payment_terms if contract.payment_terms else "Payment due within 30 days of invoice date"
        payment_text = f"""Services shall commence on the Effective Date. {payment_terms}.
        Invoices will be issued {invoice_frequency} and payment shall be made via bank transfer
        to Supplier's designated account."""
        elements.append(Paragraph(payment_text, body_style))
        elements.append(Spacer(1, 0.2*inch))

        # Page break before next sections
        elements.append(PageBreak())

        # 6. Reports
        elements.append(Paragraph("6. REPORTS:", heading_style))
        reports_text = """Supplier will provide quarterly service reports detailing music usage, playlist updates,
        and any technical issues. Reports will include license numbers and compliance documentation as required by applicable law."""
        elements.append(Paragraph(reports_text, body_style))
        elements.append(Spacer(1, 0.2*inch))

        # 7. Warranties
        elements.append(Paragraph("7. WARRANTIES:", heading_style))

        # Get warranty text from CorporatePdfTemplate if available
        warranty_text = None
        if company.parent_company:
            try:
                pdf_template = company.parent_company.pdf_template
                if pdf_template.warranty_text:
                    warranty_text = pdf_template.warranty_text
            except:
                pass

        if not warranty_text:
            warranty_text = """Supplier warrants that: (a) all music provided is properly licensed for commercial use
            in hospitality environments; (b) services will be provided in a professional and workmanlike manner;
            (c) Supplier has all necessary rights and licenses to provide the Services; (d) the Services will not
            infringe upon any third-party intellectual property rights; (e) Supplier will comply with all applicable
            laws and regulations in the provision of Services."""

        elements.append(Paragraph(warranty_text, body_style))
        elements.append(Spacer(1, 0.3*inch))

        # 8. Products & Prices (Service Breakdown)
        elements.append(Paragraph("8. PRODUCTS & PRICES:", heading_style))
        elements.append(Spacer(1, 0.1*inch))

        # Service breakdown table
        monthly_value = float(contract.monthly_value) if contract.monthly_value else base_value / 12

        price_data = [
            [Paragraph('<b>Service Description</b>', table_style),
             Paragraph('<b>Quantity</b>', table_style),
             Paragraph('<b>Monthly Fee</b>', table_style),
             Paragraph('<b>Annual Fee</b>', table_style)],
            [self._participation_products_price_description(contract, zones),
             '1',
             f'{currency_symbol}{monthly_value:,.2f}',
             f'{currency_symbol}{base_value:,.2f}'],
        ]

        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            price_data.append(['VAT (7%)', '', f'{currency_symbol}{(monthly_value * 0.07):,.2f}', f'{currency_symbol}{tax_amount:,.2f}'])
            price_data.append([Paragraph('<b>Total</b>', table_style), '',
                             Paragraph(f'<b>{currency_symbol}{(monthly_value * 1.07):,.2f}</b>', table_style),
                             Paragraph(f'<b>{currency_symbol}{total_with_tax:,.2f}</b>', table_style)])

        price_table = Table(price_data, colWidths=[2.6*inch, 1*inch, 1.5*inch, 1.4*inch])
        price_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#d9d9d9')),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 9),
            ('FONT', (0, 1), (-1, -1), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (0, -1), 'LEFT'),
            ('ALIGN', (1, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(price_table)

        # Total Contract Value for multi-year master agreements
        if ma_is_multi_year:
            years = ma_duration_months / 12
            ma_tcv_with_tax = total_with_tax * years
            duration_label = _format_duration(contract.start_date, contract.end_date)
            duration_suffix = f' ({duration_label})' if duration_label else ''
            elements.append(Spacer(1, 0.1*inch))
            elements.append(Paragraph(
                f"<b>Total Contract Value{duration_suffix}:</b> {currency_symbol}{ma_tcv_with_tax:,.2f}",
                body_style
            ))

        elements.append(Spacer(1, 0.3*inch))

        # Account Representation & Customer Service
        elements.append(Paragraph("ACCOUNT REPRESENTATION & CUSTOMER SERVICE:", heading_style))

        support_text = f"""<b>Primary Account Manager:</b> {entity_contact}<br/>
        <b>Email:</b> {entity_contact_email}<br/>
        <b>Phone:</b> {entity_contact_phone}<br/><br/>

        <b>Support Escalation Levels:</b><br/>
        <b>Level 1 - Technical Support:</b> Available 24/7 via email support@bmasiamusic.com<br/>
        <b>Level 2 - Account Management:</b> Available Monday-Friday 9 AM - 6 PM Bangkok Time<br/>
        <b>Level 3 - Management:</b> Escalated issues, response within 24 hours<br/><br/>

        For immediate technical assistance, contact our support team at support@bmasiamusic.com or call {entity_contact_phone}."""

        elements.append(Paragraph(support_text, body_style))
        elements.append(Spacer(1, 0.5*inch))

        # Signature Block
        elements.append(Paragraph("AGREED AND ACCEPTED:", heading_style))
        elements.append(Spacer(1, 0.2*inch))

        bmasia_signatory = contract.bmasia_signatory_name or 'Authorized Representative'
        bmasia_title = contract.bmasia_signatory_title or 'Managing Director'
        customer_signatory = contract.customer_signatory_name or 'Authorized Representative'
        customer_title = contract.customer_signatory_title or 'General Manager'

        signature_data = [
            [Paragraph('<b>FOR SUPPLIER:</b>', body_style), Paragraph('<b>FOR HOTEL:</b>', body_style)],
            ['', ''],
            ['_' * 40, '_' * 40],
            [bmasia_signatory, customer_signatory],
            [bmasia_title, customer_title],
            [entity_name, customer_legal_entity_name(company)],
            ['', ''],
            ['Date: _________________', 'Date: _________________'],
        ]

        signature_table = Table(signature_data, colWidths=[3.25*inch, 3.25*inch])
        signature_table.setStyle(TableStyle([
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 10),
            ('FONT', (0, 1), (-1, 2), 'DejaVuSans', 10),
            ('FONT', (0, 3), (-1, 3), 'DejaVuSans-Bold', 10),
            ('FONT', (0, 4), (-1, 4), 'DejaVuSans', 9),
            ('FONT', (0, 5), (-1, 5), 'DejaVuSans-Bold', 9),
            ('FONT', (0, 7), (-1, 7), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (-1, 0), 'LEFT'),
            ('ALIGN', (0, 1), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(signature_table)

        # Build PDF
        doc.build(elements)

        # Get PDF data
        pdf_data = buffer.getvalue()
        buffer.close()

        # Create response
        response = HttpResponse(pdf_data, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="Hilton_HPA_Attachment_A_{contract.contract_number}.pdf"'

        # Log activity
        self.log_action('VIEW', contract, {
            'action': 'Hilton HPA Attachment A PDF generated',
            'contract_number': contract.contract_number,
            'format': 'hilton_hpa',
        })

        return response

    def _number_to_roman(self, num):
        """Convert number to lowercase roman numerals"""
        val = [1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1]
        syms = ['m', 'cm', 'd', 'cd', 'c', 'xc', 'l', 'xl', 'x', 'ix', 'v', 'iv', 'i']
        roman_num = ''
        i = 0
        while num > 0:
            for _ in range(num // val[i]):
                roman_num += syms[i]
                num -= val[i]
            i += 1
        return roman_num

    def _generate_hilton_exhibit_d_pdf(self, contract):
        """Generate Hilton HPA Exhibit D - Legal Terms PDF"""
        from reportlab.lib.pagesizes import letter
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak, KeepTogether
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_JUSTIFY
        from io import BytesIO
        from django.conf import settings

        company = contract.company

        # Get entity-specific details based on billing_entity
        billing_entity = effective_billing_entity(contract)
        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            entity_name = 'BMAsia (Thailand) Co., Ltd.'
            entity_address = '725 S-Metro Building, Suite 144, Level 20, Sukhumvit Road, Klongtan Nuea Watthana, Bangkok 10110, Thailand'
            entity_phone = '+66 2153 3520'
        else:
            entity_name = 'BMAsia Limited'
            entity_address = '22nd Floor, Tai Yau Building, 181 Johnston Road, Wanchai, Hong Kong'
            entity_phone = '+66 2153 3520'

        # Create PDF buffer
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=0.75*inch, bottomMargin=0.75*inch, leftMargin=0.75*inch, rightMargin=0.75*inch)

        # Container for PDF elements
        elements = []
        styles = getSampleStyleSheet()
        _unicode_base_fonts(styles)

        # Custom styles
        title_style = ParagraphStyle(
            'ExhibitTitle',
            parent=styles['Heading1'],
            fontSize=14,
            textColor=colors.black,
            spaceAfter=12,
            spaceBefore=6,
            alignment=TA_CENTER,
            fontName='DejaVuSans-Bold'
        )

        heading_style = ParagraphStyle(
            'ExhibitHeading',
            parent=styles['Heading2'],
            fontSize=10,
            textColor=colors.black,
            spaceAfter=4,
            spaceBefore=10,
            fontName='DejaVuSans-Bold'
        )

        body_style = ParagraphStyle(
            'ExhibitBody',
            parent=styles['Normal'],
            fontSize=9,
            textColor=colors.black,
            leading=12,
            alignment=TA_JUSTIFY
        )

        # Title
        elements.append(Paragraph("EXHIBIT D", title_style))
        elements.append(Paragraph("HOTEL PARTICIPATION AGREEMENT", title_style))
        elements.append(Spacer(1, 0.2*inch))

        # Preamble
        preamble = f"""THIS HOTEL PARTICIPATION AGREEMENT (this "<b>Agreement</b>") is entered into as of
        {contract.start_date.strftime('%B %d, %Y')} (the "<b>Effective Date</b>") by and between {entity_name}
        ("<b>Supplier</b>") and {customer_legal_entity_name(company)} ("<b>Hotel</b>").
        The Hotel and Supplier may be referred to herein individually as a "<b>Party</b>" and collectively as the "<b>Parties</b>"."""

        elements.append(Paragraph(preamble, body_style))
        elements.append(Spacer(1, 0.15*inch))

        # Get legal terms from CorporatePdfTemplate if available
        custom_legal_terms = None
        if company.parent_company:
            try:
                pdf_template = company.parent_company.pdf_template
                if pdf_template.legal_terms:
                    custom_legal_terms = pdf_template.legal_terms
            except:
                pass

        # Legal sections - use custom if provided, otherwise use defaults
        if custom_legal_terms:
            # If custom legal terms provided, use them
            elements.append(Paragraph(custom_legal_terms, body_style))
        else:
            # Default Hilton-style legal terms
            legal_sections = [
                ("1. DEFINITIONS", """All capitalized terms used in this Agreement shall have the meanings set forth in
                    Attachment A or as otherwise defined herein."""),

                ("2. SERVICES", """Supplier shall provide the services described in Attachment A (the "<b>Services</b>")
                    to Hotel in accordance with the terms and conditions of this Agreement. Supplier shall perform the
                    Services in a professional and workmanlike manner consistent with industry standards."""),

                ("3. TERM", f"""This Agreement shall commence on the Effective Date and continue for a period of twelve (12)
                    months (the "<b>Initial Term</b>"), unless earlier terminated in accordance with Section 17. Upon expiration
                    of the Initial Term, this Agreement shall automatically renew for successive twelve (12) month periods
                    (each a "<b>Renewal Term</b>") unless either Party provides written notice of non-renewal at least sixty (60)
                    days prior to the end of the then-current term."""),

                ("4. FEES & EXPENSES", """Hotel shall pay Supplier the fees set forth in Attachment A (the "<b>Fees</b>").
                    All Fees are exclusive of applicable taxes, which shall be Hotel's responsibility. Payment terms are
                    specified in Attachment A. Late payments shall accrue interest at the rate of 1.5% per month or the
                    maximum rate permitted by law, whichever is less."""),

                ("5. REPRESENTATIONS & WARRANTIES", """Each Party represents and warrants that: (a) it has full power and
                    authority to enter into this Agreement; (b) this Agreement constitutes a legal, valid, and binding
                    obligation; and (c) the execution and performance of this Agreement does not violate any other agreement
                    to which it is a party. Supplier further warrants that the Services will be performed in accordance
                    with the specifications set forth in Attachment A."""),

                ("6. YOUR STATUS", """Supplier is an independent contractor and nothing in this Agreement shall be construed
                    to create a partnership, joint venture, or agency relationship between the Parties. Neither Party has
                    authority to bind the other Party or to incur obligations on behalf of the other Party without prior
                    written consent."""),

                ("7. PUBLICITY", """Neither Party shall use the other Party's name, trademarks, or logos in any publicity,
                    advertising, or promotional materials without the prior written consent of the other Party, except as
                    required by law or regulation."""),

                ("8. CONFIDENTIALITY", """Each Party agrees to hold in confidence all Confidential Information disclosed by
                    the other Party and to use such information solely for purposes of performing under this Agreement.
                    "<b>Confidential Information</b>" means all non-public information disclosed by one Party to the other,
                    whether orally or in writing, that is designated as confidential or that reasonably should be understood
                    to be confidential given the nature of the information and circumstances of disclosure."""),

                ("9. PRIVACY", """Each Party shall comply with all applicable privacy and data protection laws and regulations
                    in the performance of this Agreement. Supplier shall implement appropriate technical and organizational
                    measures to protect personal data processed in connection with the Services."""),

                ("10. MARKS", """Hotel grants Supplier a limited, non-exclusive license to use Hotel's trademarks solely as
                    necessary to perform the Services. All goodwill arising from such use shall inure to the benefit of Hotel.
                    Supplier retains all rights to its trademarks and service marks."""),

                ("11. AUDIT", """Upon reasonable notice, Hotel may audit Supplier's compliance with this Agreement no more
                    than once per year during normal business hours. Supplier shall cooperate with such audits and provide
                    reasonable access to relevant records."""),

                ("12. LAWS, LICENSES AND REGULATIONS", """Each Party shall comply with all applicable federal, state, and
                    local laws, regulations, and ordinances in the performance of this Agreement. Supplier shall obtain and
                    maintain all licenses, permits, and registrations necessary to perform the Services."""),

                ("13. LIENS", """Supplier shall not permit any liens to be filed against Hotel's property in connection with
                    the performance of Services. If any lien is filed, Supplier shall cause it to be discharged within ten (10)
                    days of notice."""),

                ("14. ASSIGNMENT, SUBCONTRACTING", """Neither Party may assign this Agreement without the prior written consent
                    of the other Party, except that Supplier may assign to an affiliate or successor. Supplier may subcontract
                    portions of the Services but shall remain responsible for subcontractor performance."""),

                ("15. INDEMNIFICATION", """Each Party ("<b>Indemnifying Party</b>") shall indemnify, defend, and hold harmless
                    the other Party ("<b>Indemnified Party</b>") from and against any claims, damages, losses, liabilities,
                    costs, and expenses (including reasonable attorneys' fees) arising out of: (a) the Indemnifying Party's
                    breach of this Agreement; (b) the Indemnifying Party's negligence or willful misconduct; or (c) the
                    Indemnifying Party's violation of applicable law."""),

                ("16. INSURANCE", """Supplier shall maintain at its own expense insurance coverage including: (a) commercial
                    general liability insurance with limits of not less than $1,000,000 per occurrence; (b) workers'
                    compensation insurance as required by law; and (c) professional liability insurance with limits of not
                    less than $1,000,000 per claim. Supplier shall provide Hotel with certificates of insurance upon request."""),

                ("17. TERMINATION", """Either Party may terminate this Agreement: (a) for convenience upon sixty (60) days
                    prior written notice; (b) immediately upon written notice if the other Party materially breaches this
                    Agreement and fails to cure within thirty (30) days of notice; or (c) immediately if the other Party
                    becomes insolvent, files for bankruptcy, or makes an assignment for the benefit of creditors."""),

                ("18. POST TERMINATION OBLIGATIONS", """Upon termination or expiration of this Agreement: (a) all outstanding
                    Fees shall become immediately due and payable; (b) each Party shall return or destroy all Confidential
                    Information of the other Party; and (c) the provisions of Sections 8, 15, 16, 18, 19, and 24 shall survive."""),

                ("19. REMEDIES", """Except as expressly provided herein, the remedies provided in this Agreement are cumulative
                    and in addition to any other remedies available at law or in equity. No failure or delay in exercising any
                    right shall constitute a waiver of that right."""),

                ("20. MISCELLANEOUS", """This Agreement may be executed in counterparts, each of which shall be deemed an
                    original. Headings are for convenience only and shall not affect interpretation. If any provision is found
                    invalid or unenforceable, the remaining provisions shall remain in full force and effect."""),

                ("21. NATURE OF AGREEMENT", """This Agreement is a commercial services agreement between independent parties.
                    Nothing herein shall be construed to create any employment relationship, franchise, or fiduciary duty."""),

                ("22. NOTICES", f"""All notices under this Agreement shall be in writing and delivered by: (a) personal delivery;
                    (b) certified mail, return receipt requested; or (c) recognized overnight courier service. Notices to Supplier
                    shall be sent to: {entity_name}, {entity_address}. Notices to Hotel shall be sent to the address set forth in
                    Attachment A."""),

                ("23. MODIFICATION; ENTIRETY OF AGREEMENT", """This Agreement, including all attachments and exhibits, constitutes
                    the entire agreement between the Parties and supersedes all prior agreements and understandings, whether oral
                    or written. This Agreement may not be modified except by a written amendment signed by both Parties."""),

                ("24. GOVERNING LAW AND VENUE", """This Agreement shall be governed by and construed in accordance with the laws
                    of Thailand, without regard to conflicts of law principles. Any disputes arising under this Agreement shall be
                    subject to the exclusive jurisdiction of the courts located in Bangkok, Thailand."""),

                ("25. COUNTERPARTS", """This Agreement may be executed in one or more counterparts, each of which shall be deemed
                    an original and all of which together shall constitute one and the same instrument. Electronic signatures shall
                    have the same force and effect as original signatures."""),
            ]

            for section_title, section_text in legal_sections:
                elements.append(Paragraph(section_title, heading_style))
                elements.append(Paragraph(section_text, body_style))
                elements.append(Spacer(1, 0.08*inch))

        # Signature section
        elements.append(Spacer(1, 0.3*inch))
        elements.append(Paragraph("IN WITNESS WHEREOF, the Parties have executed this Agreement as of the Effective Date.", body_style))
        elements.append(Spacer(1, 0.3*inch))

        bmasia_signatory = contract.bmasia_signatory_name or 'Authorized Representative'
        bmasia_title = contract.bmasia_signatory_title or 'Managing Director'
        customer_signatory = contract.customer_signatory_name or 'Authorized Representative'
        customer_title = contract.customer_signatory_title or 'General Manager'

        signature_data = [
            [Paragraph('<b>SUPPLIER:</b>', body_style), Paragraph('<b>HOTEL:</b>', body_style)],
            [entity_name, customer_legal_entity_name(company)],
            ['', ''],
            ['', ''],
            ['By: _' * 25, 'By: _' * 25],
            [f'Name: {bmasia_signatory}', f'Name: {customer_signatory}'],
            [f'Title: {bmasia_title}', f'Title: {customer_title}'],
            [f'Date: {contract.start_date.strftime("%B %d, %Y")}', 'Date: _________________'],
        ]

        signature_table = Table(signature_data, colWidths=[3.25*inch, 3.25*inch])
        signature_table.setStyle(TableStyle([
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 10),
            ('FONT', (0, 1), (-1, 1), 'DejaVuSans-Bold', 9),
            ('FONT', (0, 2), (-1, -1), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (-1, 0), 'LEFT'),
            ('ALIGN', (0, 1), (-1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        elements.append(signature_table)

        # Build PDF
        doc.build(elements)

        # Get PDF data
        pdf_data = buffer.getvalue()
        buffer.close()

        # Create response
        response = HttpResponse(pdf_data, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="Hilton_HPA_Exhibit_D_{contract.contract_number}.pdf"'

        # Log activity
        self.log_action('VIEW', contract, {
            'action': 'Hilton HPA Exhibit D PDF generated',
            'contract_number': contract.contract_number,
            'format': 'hilton_hpa',
        })

        return response

    @action(detail=True, methods=['post'], url_path='add-zones')
    def add_zones(self, request, pk=None):
        """
        Add zones to a contract (create new zones OR link existing zones).

        POST /api/v1/contracts/{id}/add-zones/
        Body: {
            "zones": [
                {"name": "Pool Bar", "platform": "soundtrack"},  # Creates new zone
                {"id": "existing-zone-uuid"},  # Links existing zone
            ]
        }

        Returns: List of created/linked zones
        """
        contract = self.get_object()
        zones_data = request.data.get('zones', [])

        if not zones_data:
            return Response(
                {'error': 'No zones provided'},
                status=status.HTTP_400_BAD_REQUEST
            )

        created_zones = []
        errors = []

        with transaction.atomic():
            for i, zone_data in enumerate(zones_data):
                try:
                    # Check if linking existing zone (has 'id') or creating new zone
                    if 'id' in zone_data:
                        # Link existing zone
                        try:
                            zone = Zone.objects.get(id=zone_data['id'])
                        except Zone.DoesNotExist:
                            errors.append(f"Zone {i+1}: Zone with id {zone_data['id']} not found")
                            continue
                    else:
                        # Create new zone
                        if 'name' not in zone_data or 'platform' not in zone_data:
                            errors.append(f"Zone {i+1}: Missing required fields 'name' or 'platform'")
                            continue

                        zone = Zone.objects.create(
                            company=contract.company,
                            name=zone_data['name'],
                            platform=zone_data['platform'],
                            status='pending',  # Default status for new zones
                            notes=zone_data.get('notes', '')
                        )

                    # Check if zone already linked to this contract
                    existing_link = ContractZone.objects.filter(
                        contract=contract,
                        zone=zone,
                        is_active=True
                    ).exists()

                    if existing_link:
                        errors.append(f"Zone {i+1}: Zone '{zone.name}' already linked to this contract")
                        continue

                    # Create ContractZone link
                    ContractZone.objects.create(
                        contract=contract,
                        zone=zone,
                        start_date=contract.start_date,
                        is_active=True,
                        notes=zone_data.get('notes', '')
                    )

                    created_zones.append(zone)

                except Exception as e:
                    errors.append(f"Zone {i+1}: {internal_error_text(request, e, 'could not be added')}")

        # Prepare response
        if errors:
            response_data = {
                'zones': ZoneSerializer(created_zones, many=True).data,
                'errors': errors,
                'success_count': len(created_zones),
                'error_count': len(errors)
            }
            return Response(response_data, status=status.HTTP_207_MULTI_STATUS)

        return Response(
            ZoneSerializer(created_zones, many=True).data,
            status=status.HTTP_201_CREATED
        )

    @action(detail=True, methods=['get'], url_path='zones')
    def get_zones(self, request, pk=None):
        """
        Get all zones (active and historical) for this contract.

        GET /api/v1/contracts/{id}/zones/
        Query params:
        - active: true/false (filter by is_active)
        - as_of: YYYY-MM-DD (get zones active on specific date)

        Returns: List of ContractZone relationships
        """
        contract = self.get_object()

        # Filter by active status if specified
        active_filter = request.query_params.get('active')
        if active_filter is not None:
            is_active = active_filter.lower() == 'true'
            queryset = contract.contract_zones.filter(is_active=is_active)
        else:
            queryset = contract.contract_zones.all()

        # Filter by date if specified
        as_of_date = request.query_params.get('as_of')
        if as_of_date:
            from datetime import datetime
            date_obj = datetime.strptime(as_of_date, '%Y-%m-%d').date()
            queryset = queryset.filter(
                start_date__lte=date_obj
            ).filter(
                Q(end_date__gte=date_obj) | Q(end_date__isnull=True)
            )

        queryset = queryset.select_related('zone', 'contract').order_by('-start_date')
        serializer = ContractZoneSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='remove-zone')
    def remove_zone(self, request, pk=None):
        """
        Remove a zone from this contract (set end_date and is_active=False).

        POST /api/v1/contracts/{id}/remove-zone/
        Body: {"zone_id": "uuid"}

        Returns: Updated ContractZone relationship
        """
        contract = self.get_object()
        zone_id = request.data.get('zone_id')

        if not zone_id:
            return Response(
                {'error': 'zone_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            contract_zone = ContractZone.objects.get(
                contract=contract,
                zone_id=zone_id,
                is_active=True
            )
        except ContractZone.DoesNotExist:
            return Response(
                {'error': 'Active zone link not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Close the relationship
        contract_zone.end_date = business_today()
        contract_zone.is_active = False
        contract_zone.save()

        return Response(
            ContractZoneSerializer(contract_zone).data,
            status=status.HTTP_200_OK
        )

    @action(detail=False, methods=['get'])
    def master_agreements(self, request):
        """List all active corporate master agreements (for dropdown selection)"""
        master_contracts = self.get_queryset().filter(
            contract_category='corporate_master',
            is_active=True
        ).order_by('-created_at')

        serializer = self.get_serializer(master_contracts, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def participation_agreements(self, request, pk=None):
        """List participation agreements under this master contract"""
        master_contract = self.get_object()

        # Verify this is a master contract
        if master_contract.contract_category != 'corporate_master':
            return Response(
                {'error': 'This endpoint only works for corporate master agreements'},
                status=status.HTTP_400_BAD_REQUEST
            )

        participation_agreements = master_contract.participation_agreements.all().order_by('-created_at')
        serializer = self.get_serializer(participation_agreements, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['put'], url_path='update-zones')
    def update_zones(self, request, pk=None):
        """
        Replace all zones for a contract with provided zone IDs.

        This is used by the ZonePicker component to update contract zones.
        Deactivates existing zone links and creates/activates new ones.
        """
        contract = self.get_object()
        zone_ids = request.data.get('zone_ids', [])

        with transaction.atomic():
            # Deactivate all current zone links
            ContractZone.objects.filter(
                contract=contract,
                is_active=True
            ).update(
                is_active=False,
                end_date=business_today()
            )

            # Create or reactivate zone links for provided zone IDs
            for zone_id in zone_ids:
                try:
                    zone = Zone.objects.get(id=zone_id)

                    # Check if link already exists (reactivate if so)
                    contract_zone, created = ContractZone.objects.update_or_create(
                        contract=contract,
                        zone=zone,
                        defaults={
                            'is_active': True,
                            'end_date': None,
                            'start_date': contract.start_date or business_today()
                        }
                    )
                except Zone.DoesNotExist:
                    continue  # Skip invalid zone IDs

        # Log the action
        self.log_action('UPDATE', contract, {
            'action': 'Zones updated',
            'zone_count': len(zone_ids)
        })

        # Return updated zone links
        active_zones = ContractZone.objects.filter(contract=contract, is_active=True)
        serializer = ContractZoneSerializer(active_zones, many=True)
        return Response(serializer.data)


class InvoiceViewSet(BaseModelViewSet):
    """ViewSet for Invoice management"""
    queryset = Invoice.objects.select_related('company', 'contract').prefetch_related('line_items').all()
    serializer_class = InvoiceSerializer
    search_fields = ['invoice_number', 'company__name']
    ordering_fields = ['created_at', 'issue_date', 'due_date', 'total_amount', 'updated_at', 'company__name']
    ordering = ['-issue_date']
    filterset_fields = ['company', 'contract', 'status', 'issue_date', 'due_date', 'payment_method', 'contract__company']

    def _generate_revenue_recognition(self, invoice):
        """Auto-generate revenue recognition schedules from invoice line items."""
        import logging
        log = logging.getLogger(__name__)
        try:
            from crm_app.services.revenue_recognition_service import RevenueRecognitionService
            service = RevenueRecognitionService()
            # Only generate if any line item has service period dates
            has_service_dates = invoice.line_items.filter(
                service_period_start__isnull=False,
                service_period_end__isnull=False,
            ).exists()
            if not has_service_dates:
                # Fall back to invoice-level service dates
                if not invoice.service_period_start or not invoice.service_period_end:
                    return
            service.generate_schedule_from_invoice(invoice)
            log.info(f"Auto-generated revenue recognition for invoice {invoice.invoice_number}")
        except Exception as e:
            log.warning(f"Revenue recognition auto-gen failed for invoice {invoice.id}: {e}")

    def perform_create(self, serializer):
        """Create invoice + auto-generate revenue recognition schedules."""
        instance = serializer.save()
        self.log_action('CREATE', instance)
        self._generate_revenue_recognition(instance)

    def perform_update(self, serializer):
        """Update invoice + regenerate revenue recognition schedules."""
        instance = serializer.save()
        self.log_action('UPDATE', instance)
        if instance.status == 'Cancelled':
            return  # Invoice.save() stopped its schedules; they are kept for the record
        # Delete old schedules and regenerate (line items may have changed)
        RevenueRecognitionSchedule.objects.filter(invoice=instance).delete()
        self._generate_revenue_recognition(instance)

    @action(detail=False, methods=['get'])
    def overdue(self, request):
        """Get overdue invoices"""
        overdue = [invoice for invoice in self.get_queryset() if invoice.is_overdue]
        serializer = self.get_serializer(overdue, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='next-number')
    def next_number(self, request):
        """Generate next sequential invoice number based on billing entity.
        Format: INV-TH-2026-0001 (Thailand) or INV-HK-2026-0001 (HK/International)
        """
        entity = request.query_params.get('entity', '')
        prefix = 'INV-TH' if 'Thailand' in entity else 'INV-HK'
        year = business_today().year
        pattern = f'{prefix}-{year}-'
        last = Invoice.objects.filter(
            invoice_number__startswith=pattern
        ).order_by('-invoice_number').first()
        if last:
            try:
                last_seq = int(last.invoice_number.split('-')[-1])
                next_seq = last_seq + 1
            except (ValueError, IndexError):
                next_seq = 1
        else:
            next_seq = 1
        invoice_number = f'{pattern}{str(next_seq).zfill(4)}'
        return Response({'invoice_number': invoice_number})

    @action(detail=True, methods=['post'])
    def send(self, request, pk=None):
        """Send invoice via email with PDF attachment"""
        from crm_app.services.email_service import EmailService

        invoice = self.get_object()
        email_service = EmailService()
        from crm_app.services.invoice_status import number_refusal, send_refusal
        refusal = send_refusal(invoice.status)
        if refusal:
            return Response({'error': refusal, 'code': 'not_sendable', 'status': invoice.status},
                            status=status.HTTP_409_CONFLICT)
        refusal = number_refusal(invoice.invoice_number)
        if refusal:
            return Response({'error': refusal, 'code': 'number_needed', 'status': invoice.status},
                            status=status.HTTP_409_CONFLICT)
        status_before = invoice.status

        # Extract email parameters from request
        recipients = request.data.get('recipients', [])
        cc = request.data.get('cc', [])
        subject = request.data.get('subject')
        body = request.data.get('body')

        # Send email via EmailService (passes request for per-user SMTP)
        success, message = email_service.send_invoice_email(
            invoice_id=invoice.id,
            recipients=recipients if recipients else None,
            cc=cc if cc else None,
            subject=subject if subject else None,
            body=body if body else None,
            sender='admin',  # Legacy parameter, will use request.user
            request=request   # Critical for per-user SMTP authentication
        )

        refusal = no_recipient_response(message)  # nobody set to receive it: 422 with a code
        if refusal is not None:
            return refusal
        if not success:
            return Response(
                {'error': safe_mail_message(request, message)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        # Email service updates the status, refresh from DB
        invoice.refresh_from_db()

        self.log_action('UPDATE', invoice, {
            'status': {'old': status_before, 'new': invoice.status},
            'action': 'Email sent' if status_before == 'Draft' else 'Email resent',
            'recipients': recipients
        })

        # Include email delivery details in response
        recent_logs = EmailLog.objects.filter(
            invoice=invoice,
            email_type='invoice_send'
        ).order_by('-created_at')[:10]

        return Response({
            'message': message,
            'status': invoice.status,
            'email_details': [{
                'to_email': log.to_email,
                'from_email': log.from_email,
                'status': log.status,
                'sent_at': log.sent_at.isoformat() if log.sent_at else None,
                'email_log_id': str(log.id),
            } for log in recent_logs]
        })

    @action(detail=True, methods=['post'], permission_classes=[IsFinanceOrAdmin])
    def cancel(self, request, pk=None):
        """Cancel an invoice that should not stand. Refused (409) once it is paid, refunded or cancelled.

        Finance and Admin, the roles that see Mark as Paid on screen.
        """
        from crm_app.services.invoice_status import InvoiceNotCancellable, cancel_invoice
        try:
            with transaction.atomic():
                invoice, old_status = cancel_invoice(self.get_object().pk)
                self.log_action('UPDATE', invoice, {
                    'status': {'old': old_status, 'new': invoice.status}, 'action': 'Invoice cancelled'})
        except InvoiceNotCancellable as refusal:
            return Response({'error': refusal.message, 'code': 'not_cancellable', 'status': refusal.status},
                            status=status.HTTP_409_CONFLICT)
        return Response({'message': 'Invoice cancelled', 'status': invoice.status})

    @action(detail=True, methods=['post'])
    def mark_paid(self, request, pk=None):
        """Mark the invoice paid once and number its receipt (crm_app/services/invoice_payments.py).

        Body (all optional): paid_date (bank date, YYYY-MM-DD, default today), send_receipt
        (true to email the receipt to the customer; default false), payment_method,
        transaction_id, notes (audit log only).
        - An invoice already Paid with a receipt gets 409 with that receipt number; nothing
          is renumbered or sent again.
        - An invoice already Paid without a receipt (set Paid by another route) gets its
          receipt number and keeps its status and its own paid date.
        """
        from crm_app.services.email_service import EmailService
        from crm_app.services.invoice_payments import (
            InvoiceNotPayable, MarkPaidRequestSerializer, earliest_payment_date,
            mark_invoice_paid, receipt_email_failure_text,
        )
        from crm_app.services.invoice_status import NumberNeeded

        invoice = self.get_object()
        body = MarkPaidRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        if data.get('paid_date') and data['paid_date'] < earliest_payment_date(invoice):
            return Response({'paid_date': [
                f'The payment date cannot be before {earliest_payment_date(invoice).isoformat()} '
                '(more than a year before the invoice was issued, or before 2000).'
            ]}, status=status.HTTP_400_BAD_REQUEST)
        paid_date = data.get('paid_date') or timezone.localdate()

        try:
            invoice, old_status, receipt_only = mark_invoice_paid(
                invoice.pk, paid_date=paid_date,
                payment_method=data.get('payment_method', ''),
                transaction_id=data.get('transaction_id', ''),
            )
        except InvoiceNotPayable as refusal:
            return Response({
                'error': refusal.message,
                'code': refusal.code,
                'status': refusal.invoice.status,
                'receipt_number': refusal.invoice.receipt_number,
                'paid_date': refusal.invoice.paid_date.isoformat() if refusal.invoice.paid_date else None,
            }, status=status.HTTP_409_CONFLICT)
        except ValueError as exc:  # no usable billing entity on the invoice or its company
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        changes = {
            'status': {'old': old_status, 'new': 'Paid'},
            'receipt_number': invoice.receipt_number,
            'paid_date': invoice.paid_date.isoformat(),
            'send_receipt': data['send_receipt'],
        }
        if receipt_only:
            changes['action'] = 'Receipt issued for an invoice already marked paid'
        if data.get('notes'):
            changes['payment_notes'] = data['notes']
        self.log_action('UPDATE', invoice, changes)

        receipt_email_status = 'not_requested'
        receipt_email_refusal = None
        if data['send_receipt']:
            try:
                success, message = EmailService().send_receipt_email(invoice_id=invoice.id, request=request)
            except Exception as exc:
                success, message = False, exc
            receipt_email_status = 'sent' if success else (
                f'failed: {receipt_email_failure_text(request, invoice, message)}')
            if not success and isinstance(message, (NoRecipient, NumberNeeded)):
                # Nobody set to receive it, or a temporary invoice number; the page matches the code.
                receipt_email_refusal = message.body()

        return Response({
            'message': ('Receipt issued for an invoice already marked paid' if receipt_only
                        else 'Invoice marked as paid'),
            'receipt_number': invoice.receipt_number,
            'paid_date': invoice.paid_date.isoformat(),
            'receipt_only': receipt_only,
            'receipt_email_status': receipt_email_status,
            'receipt_email_refusal': receipt_email_refusal,
        })

    # GET next-receipt-number was removed: nothing called it, and a number handed out without
    # the numbering lock could be issued twice. mark_paid numbers receipts.

    @action(detail=True, methods=['post'], url_path='send-receipt')
    def send_receipt(self, request, pk=None):
        """Send receipt/tax invoice via email with PDF attachment"""
        from crm_app.services.email_service import EmailService
        from crm_app.services.invoice_status import number_refusal

        invoice = self.get_object()
        if not invoice.receipt_number:
            return Response(
                {'error': 'No receipt generated for this invoice'},
                status=status.HTTP_400_BAD_REQUEST
            )

        refusal = number_refusal(invoice.invoice_number, 'receipt')
        if refusal:
            return Response(refusal.body(), status=status.HTTP_409_CONFLICT)

        email_service = EmailService()
        recipients = request.data.get('recipients', [])
        cc = request.data.get('cc', [])
        subject = request.data.get('subject')
        body = request.data.get('body')

        success, message = email_service.send_receipt_email(
            invoice_id=invoice.id,
            recipients=recipients if recipients else None,
            cc=cc if cc else None,
            subject=subject if subject else None,
            body=body if body else None,
            request=request
        )

        refusal = no_recipient_response(message)  # nobody set to receive it: 422 with a code
        if refusal is not None:
            return refusal
        if not success:
            return Response(
                {'error': safe_mail_message(request, message)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        invoice.refresh_from_db()
        self.log_action('UPDATE', invoice, {
            'action': 'Receipt email sent',
            'receipt_number': invoice.receipt_number,
            'recipients': recipients
        })

        return Response({
            'message': message,
            'receipt_number': invoice.receipt_number,
        })

    # An export: the finance role (crm_app.permissions.IsFinanceOrAdmin) and a website sign-in.
    @action(detail=False, methods=['get'], url_path='export-quickbooks', permission_classes=[FinanceOrAdminOnWebsite])
    def export_quickbooks(self, request):
        """
        Export invoices as IIF file for QuickBooks Pro 2016 import.

        Query params:
            billing_entity: Filter by company billing entity (REQUIRED)
            status: Invoice status filter (comma-separated, e.g. "Sent,Paid")
            date_from: Start date (YYYY-MM-DD)
            date_to: End date (YYYY-MM-DD)
            ar_account_thb: QB AR account for THB invoices
            ar_account_usd: QB AR account for USD invoices
            income_account_syb: QB income account for Soundtrack line items
            income_account_bms: QB income account for Beat Breeze line items
            income_account_default: QB income account fallback for other items
            tax_account: QB VAT/tax payable account name (default: VAT Payable)
        """
        from crm_app.services.quickbooks_export_service import QuickBooksExportService

        billing_entity = request.query_params.get('billing_entity', '')
        if not billing_entity:
            return Response(
                {'error': 'billing_entity is required. Select BMAsia Thailand or BMAsia Limited.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        status_filter = request.query_params.get('status', '')
        date_from = request.query_params.get('date_from', '')
        date_to = request.query_params.get('date_to', '')

        # Per-currency AR accounts
        ar_accounts = {
            'THB': request.query_params.get('ar_account_thb', 'Accounts Receivable'),
            'USD': request.query_params.get('ar_account_usd', 'Accounts Receivable'),
        }
        # Per-product income accounts
        income_accounts = {
            'syb': request.query_params.get('income_account_syb', 'Service Revenue'),
            'bms': request.query_params.get('income_account_bms', 'Service Revenue'),
            'default': request.query_params.get('income_account_default', 'Service Revenue'),
        }
        tax_account = request.query_params.get('tax_account', 'VAT Payable')

        queryset = Invoice.objects.select_related('company').prefetch_related('line_items')

        queryset = filter_document_entity(queryset, billing_entity)
        if status_filter:
            statuses = [s.strip() for s in status_filter.split(',')]
            queryset = queryset.filter(status__in=statuses)
        if date_from:
            queryset = queryset.filter(issue_date__gte=date_from)
        if date_to:
            queryset = queryset.filter(issue_date__lte=date_to)

        queryset = queryset.order_by('issue_date')

        if not queryset.exists():
            return Response(
                {'error': 'No invoices match the selected filters'},
                status=status.HTTP_404_NOT_FOUND
            )

        service = QuickBooksExportService()
        iif_buffer = service.generate_iif(queryset, ar_accounts, income_accounts, tax_account)

        entity_abbr = 'BMAT' if 'Thailand' in billing_entity else 'BMAL'
        filename = f'invoices-{entity_abbr}-{business_today().strftime("%Y%m%d")}.iif'

        response = HttpResponse(iif_buffer.getvalue(), content_type='text/plain; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response

    @action(detail=True, methods=['get'])
    def pdf(self, request, pk=None):
        """Generate and download PDF for invoice"""
        invoice = self.get_object()
        # Invoices always use the owner-approved commercial design. The old
        # live flag is intentionally ignored so configuration cannot regress.
        return self._build_invoice_pdf_v2_response(invoice, is_receipt=False, preview=False)

    @action(detail=True, methods=['get'], url_path='receipt-pdf')
    def receipt_pdf(self, request, pk=None):
        """Generate and download Receipt/Tax Invoice PDF"""
        from django.conf import settings
        invoice = self.get_object()
        if not invoice.receipt_number:
            return Response({'error': 'No receipt generated for this invoice'}, status=status.HTTP_400_BAD_REQUEST)
        if settings.COMMERCIAL_DOCUMENT_V2_RECEIPT_LIVE:
            return self._build_invoice_pdf_v2_response(invoice, is_receipt=True, preview=False)
        return self._build_invoice_pdf(invoice, is_receipt=True)

    @action(
        detail=True,
        methods=['get'],
        url_path='preview-pdf',
        permission_classes=[CommercialDocumentPreviewPermission],
    )
    def preview_pdf(self, request, pk=None):
        """Render the owner-approved v2 invoice preview without CRM side effects."""
        from django.conf import settings
        if not settings.COMMERCIAL_DOCUMENT_V2_PREVIEW_ENABLED:
            return Response({'error': 'Commercial document v2 preview is disabled'}, status=status.HTTP_404_NOT_FOUND)
        return self._build_invoice_pdf_v2_response(self.get_object(), is_receipt=False, preview=True)

    @action(
        detail=True,
        methods=['get'],
        url_path='preview-receipt-pdf',
        permission_classes=[CommercialDocumentPreviewPermission],
    )
    def preview_receipt_pdf(self, request, pk=None):
        """Render a v2 receipt preview without CRM side effects."""
        from django.conf import settings
        invoice = self.get_object()
        if not settings.COMMERCIAL_DOCUMENT_V2_PREVIEW_ENABLED:
            return Response({'error': 'Commercial document v2 preview is disabled'}, status=status.HTTP_404_NOT_FOUND)
        if not invoice.receipt_number:
            return Response({'error': 'No receipt generated for this invoice'}, status=status.HTTP_400_BAD_REQUEST)
        return self._build_invoice_pdf_v2_response(invoice, is_receipt=True, preview=True)

    def _build_invoice_pdf_v2_response(self, invoice, *, is_receipt, preview):
        """HTTP adapter around the request-free v2 invoice renderer."""
        from django.conf import settings
        from crm_app.commercial_pdf import entity_profile_for
        from crm_app.invoice_pdf_v2 import build_invoice_pdf_v2

        try:
            entity = entity_profile_for(effective_billing_entity(invoice))
        except ValueError as exc:
            return Response(
                {'error': str(exc), 'code': 'UNSUPPORTED_BILLING_ENTITY'},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        logo_path = os.path.join(
            settings.BASE_DIR, 'crm_app', 'static', 'crm_app', 'images', 'bmasia_logo.png'
        )
        pdf_data = build_invoice_pdf_v2(
            invoice,
            entity,
            logo_path,
            format_address_multiline,
            is_receipt=is_receipt,
            preview=preview,
        )
        response = HttpResponse(pdf_data, content_type='application/pdf')
        if is_receipt:
            filename = f"Receipt_Tax_Invoice_{invoice.receipt_number}.pdf"
        else:
            filename = f"Invoice_{invoice.invoice_number}.pdf"
        if preview:
            filename = f"PREVIEW_ONLY_{filename}"
            response['Content-Disposition'] = f'inline; filename="{filename}"'
            response['Cache-Control'] = 'private, no-store, max-age=0'
            response['Pragma'] = 'no-cache'
            response['X-Content-Type-Options'] = 'nosniff'
        else:
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            raw_request = getattr(self.request, '_request', self.request)
            if not getattr(raw_request, '_bmasia_suppress_pdf_activity', False):
                doc_type = 'Receipt/Tax Invoice' if is_receipt else 'Invoice'
                self.log_action('VIEW', invoice, {
                    'action': f'{doc_type} PDF generated and downloaded',
                    'invoice_number': invoice.invoice_number,
                    'receipt_number': invoice.receipt_number if is_receipt else None,
                    'status': invoice.status,
                    'layout': 'commercial_v2',
                })
        return response

    def _build_invoice_pdf(self, invoice, is_receipt=False):
        """Shared PDF builder for both invoice and receipt/tax invoice"""
        from reportlab.lib.pagesizes import letter
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Spacer, Image, HRFlowable, KeepTogether
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.enums import TA_LEFT, TA_RIGHT, TA_CENTER
        from io import BytesIO
        from django.conf import settings
        import os
        from decimal import Decimal
        # Receipts still use this layout while COMMERCIAL_DOCUMENT_V2_RECEIPT_LIVE
        # is off; a Thai bill-to name must not print as boxes here either.
        from crm_app.pdf_thai import ThaiAwareParagraph as Paragraph

        company = invoice.company

        # Get entity-specific details based on billing_entity
        billing_entity = effective_billing_entity(invoice)
        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            entity_name = 'BMAsia (Thailand) Co., Ltd.'
            entity_address = '725 S-Metro Building, Suite 144, Level 20, Sukhumvit Road, Klongtan Nuea Watthana, Bangkok 10110, Thailand'
            entity_phone = '+66 2153 3520'
            entity_tax = '0105548025073'
            entity_bank = 'TMBThanachart Bank, Thonglor Soi 17 Branch'
            entity_swift = 'TMBKTHBK'
            entity_account = '916-1-00579-9'
            payment_terms_default = 'by bank transfer on a net received, paid in full basis, with no offset to BMA\'s TMB-Thanachart Bank, Bangkok, Thailand due immediately on invoicing to activate the music subscription. All outbound and inbound bank transfer fees are borne by the Client in remitting payments as invoiced less Withholding Tax required by Thai Law.'
        else:  # BMAsia Limited (Hong Kong)
            entity_name = 'BMAsia Limited'
            entity_address = '22nd Floor, Tai Yau Building, 181 Johnston Road, Wanchai, Hong Kong'
            entity_phone = '+66 2153 3520'
            entity_tax = None
            entity_bank = 'HSBC, HK'
            entity_swift = 'HSBCHKHHHKH'
            entity_account = '808-021570-838'
            payment_terms_default = 'by bank transfer on a net received, paid in full basis, with no offset to BMA\'s HSBC Bank, Hong Kong due immediately as invoiced to activate the music subscription. All Bank transfer fees, and all taxes are borne by the Client in remitting payments as invoiced.'

        # Create PDF buffer
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=0.4*inch, bottomMargin=0.75*inch)

        # Footer callback — draws at fixed bottom position on every page
        def draw_invoice_footer(canvas_obj, doc_obj):
            canvas_obj.saveState()
            page_width = letter[0]
            # Gray separator line
            canvas_obj.setStrokeColor(colors.HexColor('#e0e0e0'))
            canvas_obj.setLineWidth(1)
            canvas_obj.line(doc_obj.leftMargin, 0.65*inch, page_width - doc_obj.rightMargin, 0.65*inch)
            # Footer text
            canvas_obj.setFont('DejaVuSans-Bold', 8)
            canvas_obj.setFillColor(colors.HexColor('#888888'))
            canvas_obj.drawCentredString(page_width / 2, 0.48*inch, entity_name)
            canvas_obj.setFont('DejaVuSans', 8)
            canvas_obj.drawCentredString(page_width / 2, 0.33*inch, f"{entity_address} | Phone: {entity_phone}")
            canvas_obj.restoreState()

        # Container for PDF elements
        elements = []
        styles = getSampleStyleSheet()
        _unicode_base_fonts(styles)

        # Custom styles - Modern 2025 design
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=24,
            textColor=colors.HexColor('#424242'),
            spaceAfter=12,
            fontName='DejaVuSans-Bold'
        )

        heading_style = ParagraphStyle(
            'CustomHeading',
            parent=styles['Heading2'],
            fontSize=12,
            textColor=colors.HexColor('#424242'),
            spaceAfter=8,
            spaceBefore=8,
            fontName='DejaVuSans-Bold'
        )

        body_style = ParagraphStyle(
            'CustomBody',
            parent=styles['Normal'],
            fontSize=10,
            textColor=colors.HexColor('#424242'),
            leading=14
        )

        small_style = ParagraphStyle(
            'SmallText',
            parent=styles['Normal'],
            fontSize=8,
            textColor=colors.HexColor('#757575'),
            leading=11
        )

        # Header - BMAsia Logo (properly sized with aspect ratio preserved)
        logo_path = os.path.join(settings.BASE_DIR, 'crm_app', 'static', 'crm_app', 'images', 'bmasia_logo.png')
        try:
            if os.path.exists(logo_path):
                logo = Image(logo_path, width=160, height=64, kind='proportional')
                logo.hAlign = 'LEFT'
                elements.append(logo)
            else:
                # Fallback to text if logo not found
                elements.append(Paragraph("BM ASIA", title_style))
        except Exception:
            # Fallback to text if image loading fails
            elements.append(Paragraph("BM ASIA", title_style))

        # Orange accent line
        elements.append(Spacer(1, 0.1*inch))
        elements.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor('#FFA500'), spaceBefore=0, spaceAfter=0))
        elements.append(Spacer(1, 0.2*inch))

        # Invoice title with orange color
        invoice_title_style = ParagraphStyle(
            'InvoiceTitle',
            parent=styles['Heading1'],
            fontSize=24,
            textColor=colors.HexColor('#FFA500'),
            spaceAfter=20,
            alignment=TA_CENTER,
            fontName='DejaVuSans-Bold'
        )
        doc_title = "RECEIPT / TAX INVOICE" if is_receipt else "INVOICE"
        elements.append(Paragraph(doc_title, invoice_title_style))

        # Document metadata table (modern grid layout)
        if is_receipt:
            metadata_data = [
                ['Receipt No.', 'Invoice Ref.', 'Payment Date', 'Status'],
                [invoice.receipt_number,
                 invoice.invoice_number,
                 invoice.paid_date.strftime('%b %d, %Y') if invoice.paid_date else '—',
                 'PAID']
            ]
        else:
            metadata_data = [
                ['Invoice Number', 'Issue Date', 'Due Date', 'Status'],
                [invoice.invoice_number,
                 invoice.issue_date.strftime('%b %d, %Y'),
                 invoice.due_date.strftime('%b %d, %Y'),
                 invoice.status]
            ]

        metadata_table = Table(metadata_data, colWidths=[1.7*inch, 1.7*inch, 1.7*inch, 1.8*inch])
        metadata_table.setStyle(TableStyle([
            # Header row - orange background
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#FFA500')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 10),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
            ('TOPPADDING', (0, 0), (-1, 0), 10),

            # Data row
            ('FONT', (0, 1), (-1, 1), 'DejaVuSans', 10),
            ('TEXTCOLOR', (0, 1), (-1, 1), colors.HexColor('#424242')),
            ('ALIGN', (0, 1), (-1, 1), 'CENTER'),
            ('TOPPADDING', (0, 1), (-1, 1), 10),
            ('BOTTOMPADDING', (0, 1), (-1, 1), 10),

            # Grid
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e0e0e0')),
        ]))
        elements.append(metadata_table)
        elements.append(Spacer(1, 0.25*inch))

        # Two-column From/Bill To section with card styling (like Quote)
        from_header_style = ParagraphStyle(
            'FromHeader',
            parent=styles['Normal'],
            fontSize=8,
            textColor=colors.HexColor('#888888'),
            spaceAfter=4,
            fontName='DejaVuSans-Bold'
        )

        from_content_style = ParagraphStyle(
            'FromContent',
            parent=styles['Normal'],
            fontSize=10,
            leading=14,
            textColor=colors.HexColor('#333333'),
        )

        # Create card-style FROM section
        from_lines = [f'<b>{entity_name}</b>']
        if billing_entity == 'BMAsia (Thailand) Co., Ltd.':
            from_lines.append('Head Office')
        from_lines.append(entity_address)
        from_lines.append(f'Phone: {entity_phone}')
        if entity_tax:
            from_lines.append(f'Tax ID: {entity_tax}')
        from_content = Paragraph('<br/>'.join(from_lines), from_content_style)

        from_card_data = [
            [Paragraph('FROM', from_header_style)],
            [from_content]
        ]
        from_card = Table(from_card_data, colWidths=[3.3*inch])
        from_card.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#FFF8F0')),
            ('TOPPADDING', (0, 0), (-1, 0), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 0),
            ('TOPPADDING', (0, 1), (-1, 1), 4),
            ('BOTTOMPADDING', (0, 1), (-1, 1), 12),
            # Deep amber accent line under header
            ('LINEBELOW', (0, 0), (-1, 0), 2, colors.HexColor('#E8910C')),
        ]))

        # Create card-style BILL TO section. Stored values are plain text;
        # escape each once for Paragraph markup.
        bill_to_lines = [f'<b>{paragraph_text(company.legal_entity_name or company.name)}</b>']
        if getattr(company, 'branch', ''):
            bill_to_lines.append(f'({paragraph_text(company.branch)})')
        if getattr(invoice, 'property_name', ''):
            bill_to_lines.append(f'Property: {paragraph_text(invoice.property_name)}')
        if getattr(company, 'tax_id', ''):
            bill_to_lines.append(f'Tax ID: {paragraph_text(company.tax_id)}')
        bill_addr = paragraph_address_multiline(company)
        if bill_addr:
            bill_to_lines.append(bill_addr)
        bill_to_content = Paragraph('<br/>'.join(bill_to_lines), from_content_style)

        bill_card_data = [
            [Paragraph('BILL TO', from_header_style)],
            [bill_to_content]
        ]
        bill_card = Table(bill_card_data, colWidths=[3.3*inch])
        bill_card.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#FFF8F0')),
            ('TOPPADDING', (0, 0), (-1, 0), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 0),
            ('TOPPADDING', (0, 1), (-1, 1), 4),
            ('BOTTOMPADDING', (0, 1), (-1, 1), 12),
            # Deep amber accent line under header
            ('LINEBELOW', (0, 0), (-1, 0), 2, colors.HexColor('#E8910C')),
        ]))

        # Combine into two-column layout
        from_bill_table = Table([[from_card, bill_card]], colWidths=[3.45*inch, 3.45*inch])
        from_bill_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))
        elements.append(from_bill_table)
        elements.append(Spacer(1, 0.25*inch))

        # Contract reference (only if invoice has a contract)
        if invoice.contract:
            contract_text = f"<b>Contract:</b> {paragraph_text(invoice.contract.contract_number)}"
            if invoice.contract.service_type:
                contract_text += f"<br/><b>Service:</b> {invoice.contract.get_service_type_display()}"
            elements.append(Paragraph(contract_text, body_style))
        elements.append(Spacer(1, 0.3*inch))

        # Service description section
        elements.append(Paragraph("Services:", heading_style))

        # Currency symbol
        currency_symbol = currency_prefix(invoice.currency)

        # Build services table from persisted line items (or fallback for legacy invoices)
        line_items = invoice.line_items.all()
        if line_items.exists():
            # Check if any line items have product_service
            has_product = any(getattr(item, 'product_service', '') for item in line_items)
            if has_product:
                services_data = [['Product/Service', 'Description', 'Qty', 'Unit Price', 'Amount']]
            else:
                services_data = [['Description', 'Qty', 'Unit Price', 'Amount']]
            for item in line_items:
                item_subtotal = item.quantity * item.unit_price
                # Build description with optional per-line service period
                desc_text = paragraph_lines(item.description) if item.description else ''
                period_start = getattr(item, 'service_period_start', None)
                period_end = getattr(item, 'service_period_end', None)
                if period_start and period_end:
                    desc_text += f"<br/><font size=7 color='#666666'>Service: {period_start.strftime('%b %d, %Y')} – {period_end.strftime('%b %d, %Y')}</font>"
                elif period_start:
                    desc_text += f"<br/><font size=7 color='#666666'>From: {period_start.strftime('%b %d, %Y')}</font>"

                row = []
                if has_product:
                    row.append(Paragraph(paragraph_text(getattr(item, 'product_service', '') or ''), body_style))
                row.extend([
                    Paragraph(desc_text, body_style),
                    f"{item.quantity:,.0f}" if item.quantity == int(item.quantity) else f"{item.quantity:,.2f}",
                    f"{currency_symbol}{item.unit_price:,.2f}",
                    f"{currency_symbol}{item_subtotal:,.2f}"
                ])
                services_data.append(row)
            if has_product:
                services_table = Table(services_data, colWidths=[1.5*inch, 2.2*inch, 0.6*inch, 1.15*inch, 1.15*inch])
            else:
                services_table = Table(services_data, colWidths=[3.5*inch, 0.7*inch, 1.35*inch, 1.35*inch])
        else:
            # Fallback for legacy invoices without persisted line items
            services_data = [
                ['Description', 'Amount']
            ]
            if invoice.contract:
                service_description = f"{invoice.contract.get_service_type_display() if invoice.contract.service_type else 'Professional Services'}"
                if invoice.contract.service_type:
                    service_description += f"<br/><font size=8>Contract: {paragraph_text(invoice.contract.contract_number)}</font>"
                    service_description += f"<br/><font size=8>Period: {invoice.contract.start_date.strftime('%b %d, %Y')} - {invoice.contract.end_date.strftime('%b %d, %Y')}</font>"
            else:
                service_description = 'Professional Services'
            services_data.append([
                Paragraph(service_description, body_style),
                f"{currency_symbol}{invoice.amount:,.2f}"
            ])
            services_table = Table(services_data, colWidths=[5*inch, 1.9*inch])

        services_table.setStyle(TableStyle([
            # Header row
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#FFA500')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 10),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),

            # Data rows
            ('FONT', (0, 1), (-1, -1), 'DejaVuSans', 9),
            ('TEXTCOLOR', (0, 1), (-1, -1), colors.HexColor('#212121')),
            ('ALIGN', (1, 1), (-1, -1), 'RIGHT'),
            ('ALIGN', (0, 1), (0, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 1), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 8),

            # Grid
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e0e0e0')),

            # Alternating row colors
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f5f5f5')]),
        ]))

        elements.append(services_table)
        elements.append(Spacer(1, 0.2*inch))

        # Totals section
        totals_data = []

        if invoice.amount > 0:
            totals_data.append(['Subtotal:', f"{currency_symbol}{invoice.amount:,.2f}"])

        if invoice.discount_amount > 0:
            discount_pct = (invoice.discount_amount / invoice.amount * 100) if invoice.amount > 0 else 0
            totals_data.append([f'Discount ({discount_pct:.0f}%):', f"-{currency_symbol}{invoice.discount_amount:,.2f}"])

        if invoice.tax_amount > 0:
            # Determine tax label based on billing entity
            tax_label = "VAT" if billing_entity == 'BMAsia (Thailand) Co., Ltd.' else "Tax"
            taxable_amount = invoice.amount - invoice.discount_amount
            tax_pct = (invoice.tax_amount / taxable_amount * 100) if taxable_amount > 0 else 0
            totals_data.append([f'{tax_label} ({tax_pct:.0f}%):', f"{currency_symbol}{invoice.tax_amount:,.2f}"])

        totals_data.append(['<b>Total Amount:</b>', f"<b>{currency_symbol}{invoice.total_amount:,.2f}</b>"])

        # Convert to Paragraphs for HTML rendering
        totals_data_parsed = []
        for label, value in totals_data:
            totals_data_parsed.append([
                Paragraph(label, body_style),
                Paragraph(value, body_style)
            ])

        totals_table = Table(totals_data_parsed, colWidths=[5*inch, 1.9*inch])
        totals_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, -1), 'RIGHT'),
            ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
            ('FONT', (0, 0), (-1, -1), 'DejaVuSans', 10),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.HexColor('#424242')),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            # Bold the last row (Total)
            ('FONT', (0, -1), (-1, -1), 'DejaVuSans-Bold', 12),
            ('LINEABOVE', (0, -1), (-1, -1), 1, colors.HexColor('#FFA500')),
        ]))

        elements.append(totals_table)

        # Service Period (if specified)
        if invoice.service_period_start and invoice.service_period_end:
            period_text = f"<b>Service Period:</b> {invoice.service_period_start.strftime('%B %d, %Y')} – {invoice.service_period_end.strftime('%B %d, %Y')}"
            elements.append(Spacer(1, 0.1*inch))
            elements.append(Paragraph(period_text, body_style))

        elements.append(Spacer(1, 0.2*inch))

        # Bank Details + Payment Status + Payment Terms — wrapped in KeepTogether
        # to prevent page breaks splitting this section
        payment_section = []

        # Bank Details
        payment_section.append(Paragraph("BANK DETAILS FOR PAYMENT", heading_style))

        bank_data = [
            ['Beneficiary', entity_name],
            ['Bank', entity_bank],
            ['SWIFT Code', entity_swift],
            ['Account Number', entity_account],
        ]

        bank_table = Table(bank_data, colWidths=[2*inch, 4.9*inch])
        bank_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f5f5f5')),
            ('FONT', (0, 0), (0, -1), 'DejaVuSans-Bold', 10),
            ('FONT', (1, 0), (1, -1), 'DejaVuSans', 10),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.HexColor('#424242')),
            ('ALIGN', (0, 0), (0, -1), 'LEFT'),
            ('ALIGN', (1, 0), (1, -1), 'LEFT'),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('LINEBELOW', (0, 0), (-1, -2), 0.5, colors.HexColor('#e0e0e0')),
        ]))
        payment_section.append(bank_table)
        payment_section.append(Spacer(1, 0.15*inch))

        # Payment terms — use stored text, fall back to entity default
        payment_section.append(Paragraph("Payment Terms:", heading_style))
        if invoice.payment_terms_text:
            pt_text = invoice.payment_terms_text
        else:
            pt_text = payment_terms_default
        pt_formatted = paragraph_lines(pt_text)
        payment_section.append(Paragraph(pt_formatted, body_style))

        elements.append(KeepTogether(payment_section))
        elements.append(Spacer(1, 0.2*inch))

        # Notes (if any) — also wrapped in KeepTogether
        if invoice.notes:
            notes_section = []
            notes_section.append(Paragraph("Notes:", heading_style))
            notes_text = paragraph_lines(invoice.notes)
            notes_section.append(Paragraph(notes_text, body_style))
            elements.append(KeepTogether(notes_section))
            elements.append(Spacer(1, 0.2*inch))

        # Build PDF with fixed footer on every page
        doc.build(elements, onFirstPage=draw_invoice_footer, onLaterPages=draw_invoice_footer)

        # Get PDF data
        pdf_data = buffer.getvalue()
        buffer.close()

        # Create response
        response = HttpResponse(pdf_data, content_type='application/pdf')
        if is_receipt:
            response['Content-Disposition'] = f'attachment; filename="Receipt_Tax_Invoice_{invoice.receipt_number}.pdf"'
        else:
            response['Content-Disposition'] = f'attachment; filename="Invoice_{invoice.invoice_number}.pdf"'

        # MCP generation is a read-only inspection path. The internal request
        # marker cannot be supplied by an external HTTP caller, so ordinary UI
        # downloads retain their existing activity record.
        raw_request = getattr(self.request, '_request', self.request)
        if not getattr(raw_request, '_bmasia_suppress_pdf_activity', False):
            doc_type = 'Receipt/Tax Invoice' if is_receipt else 'Invoice'
            self.log_action('VIEW', invoice, {
                'action': f'{doc_type} PDF generated and downloaded',
                'invoice_number': invoice.invoice_number,
                'receipt_number': invoice.receipt_number if is_receipt else None,
                'status': invoice.status
            })

        return response


class QuoteViewSet(BaseModelViewSet):
    """ViewSet for Quote management"""
    queryset = Quote.objects.all().prefetch_related(
        'line_items',
        'attachments',
        'activities'
    ).select_related('company', 'contact', 'opportunity', 'created_by')
    serializer_class = QuoteSerializer
    search_fields = ['quote_number', 'company__name', 'notes']
    ordering_fields = ['created_at', 'quote_number', 'total_value', 'valid_until', 'status', 'updated_at', 'company__name']
    ordering = ['-created_at']
    filterset_fields = ['company', 'status', 'contact', 'opportunity', 'currency']

    def get_queryset(self):
        """Optimize queryset based on action"""
        queryset = super().get_queryset()

        if self.action == 'list':
            queryset = queryset.prefetch_related(
                'line_items', 'attachments__uploaded_by', 'activities__user',
            )
        elif self.action == 'retrieve':
            queryset = queryset.prefetch_related(
                'line_items',
                'attachments',
                'attachments__uploaded_by',
                'activities',
                'activities__user'
            )

        return queryset

    @staticmethod
    def _drop_copied_line_discounts(serializer):
        """Subtract line discounts once when the write repeats them in discount_amount."""
        from crm_app.services.quote_discounts import sends_copied_line_discounts
        if sends_copied_line_discounts(serializer.validated_data, serializer.instance):
            serializer.validated_data['discount_amount'] = Decimal('0')

    def perform_update(self, serializer):
        self._drop_copied_line_discounts(serializer)
        super().perform_update(serializer)

    def perform_create(self, serializer):
        """Auto-create or link Opportunity when a Quote is created without one."""
        self._drop_copied_line_discounts(serializer)
        instance = serializer.save(created_by=self.request.user)

        # If the quote already has an opportunity linked, just log and return
        if instance.opportunity:
            self.log_action('CREATE', instance)
            return

        # Skip opportunity auto-creation for renewal quotes
        if instance.quote_type == 'renewal':
            self.log_action('CREATE', instance)
            return

        # Infer service_type from quote line items
        service_type = None
        items = instance.line_items.all()
        has_soundtrack = any('soundtrack' in (i.product_service or '').lower() for i in items)
        has_beatbreeze = any(
            'beat breeze' in (i.product_service or '').lower() or
            'beatbreeze' in (i.product_service or '').lower().replace(' ', '')
            for i in items
        )
        if has_soundtrack and not has_beatbreeze:
            service_type = 'soundtrack'
        elif has_beatbreeze and not has_soundtrack:
            service_type = 'beatbreeze'

        # Build a meaningful opportunity name
        service_labels = {'soundtrack': 'Soundtrack', 'beatbreeze': 'Beat Breeze'}
        service_label = service_labels.get(service_type, 'New Deal')
        opp_name = f"{instance.company.name} - {service_label}"

        # Look for an existing active opportunity for this company in early stages
        existing_opp = Opportunity.objects.counted().filter(
            company=instance.company,
            stage__in=['Contacted', 'Quotation Sent']
        ).order_by('-created_at').first()

        if existing_opp:
            # Link quote to existing opportunity and advance stage if needed
            instance.opportunity = existing_opp
            instance.save(update_fields=['opportunity'])
            if existing_opp.stage == 'Contacted':
                existing_opp.stage = 'Quotation Sent'
                existing_opp.save(update_fields=['stage', 'updated_at'])
            # Backfill service_type if the existing opportunity doesn't have one
            if not existing_opp.service_type and service_type:
                existing_opp.service_type = service_type
                existing_opp.save(update_fields=['service_type', 'updated_at'])
        else:
            # Auto-create a new opportunity
            new_opp = Opportunity.objects.create(
                company=instance.company,
                name=opp_name,
                stage='Quotation Sent',
                owner=self.request.user,
                expected_value=instance.total_value or 0,
                probability=25,
                lead_source='Other',
                service_type=service_type,
            )
            instance.opportunity = new_opp
            instance.save(update_fields=['opportunity'])
            # Auto-create follow-up task for the new opportunity
            Task.objects.create(
                company=instance.company,
                assigned_to=self.request.user,
                created_by=self.request.user,
                title=f"Follow up with {instance.company.name}",
                description=f"Follow up on opportunity: {new_opp.name}",
                priority='Medium',
                status='To Do',
                task_type='Follow-up',
                due_date=timezone.now() + timedelta(days=3),
                related_opportunity=new_opp,
            )

        self.log_action('CREATE', instance)

    @action(detail=False, methods=['get'])
    def expiring_soon(self, request):
        """Get quotes expiring within 7 days"""
        today = business_today()
        expiring = self.get_queryset().filter(
            valid_until__lte=today + timedelta(days=7),
            valid_until__gte=today,
            status__in=['Draft', 'Sent']
        )
        serializer = self.get_serializer(expiring, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def convert_to_contract(self, request, pk=None):
        """Create a Draft contract from this quote: copies terms + line items, derives service
        locations, links the quote. Idempotent — returns the existing contract if one already links
        this quote (no duplicate). Optional JSON body overrides: start_date, end_date,
        contract_duration_months, billing_frequency, property_name, notes, price_per_zone,
        customer_contact_name/title/email."""
        from crm_app.services.quote_conversion import convert_quote_to_contract
        quote = self.get_object()
        body = request.data if isinstance(request.data, dict) else {}
        contract, info = convert_quote_to_contract(quote, body)
        if not info.get('already_existed'):
            self.log_action('CREATE', contract, {
                'action': 'Converted from quote', 'quote_number': quote.quote_number,
                'service_locations_derived': info.get('service_locations_derived')})
        code = status.HTTP_200_OK if info.get('already_existed') else status.HTTP_201_CREATED
        payload = {'message': info['message'], 'contract': ContractSerializer(contract).data}
        if info.get('already_existed'):
            payload['already_existed'] = True
        return Response(payload, status=code)

    @action(detail=True, methods=['post'])
    def send(self, request, pk=None):
        """Send quote via email with PDF attachment"""
        from crm_app.services.email_service import EmailService

        quote = self.get_object()
        email_service = EmailService()

        # Extract email parameters from request
        recipients = request.data.get('recipients', [])
        cc = request.data.get('cc', [])
        subject = request.data.get('subject')
        body = request.data.get('body')

        # Send email via EmailService (passes request for per-user SMTP)
        success, message = email_service.send_quote_email(
            quote_id=quote.id,
            recipients=recipients if recipients else None,
            cc=cc if cc else None,
            subject=subject if subject else None,
            body=body if body else None,
            sender='admin',  # Legacy parameter, will use request.user
            request=request   # Critical for per-user SMTP authentication
        )

        refusal = no_recipient_response(message)  # nobody set to receive it: 422 with a code
        if refusal is not None:
            return refusal
        if not success:
            return Response(
                {'error': safe_mail_message(request, message)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        # Email service updates the status, refresh from DB
        quote.refresh_from_db()

        # Create activity
        QuoteActivity.objects.create(
            quote=quote,
            user=request.user if request.user.is_authenticated else None,
            activity_type='Sent',
            description=f'Quote {quote.quote_number} was sent to {quote.company.name}'
        )

        self.log_action('UPDATE', quote, {
            'status': {'old': 'Draft', 'new': 'Sent'},
            'action': 'Email sent',
            'recipients': recipients
        })

        # Auto-enroll in prospect sequences (quote_sent trigger)
        try:
            from crm_app.services.prospect_enrollment_service import ProspectEnrollmentService
            enrolled = ProspectEnrollmentService.auto_enroll_quote_sent(quote)
            if enrolled:
                import logging
                logging.getLogger(__name__).info(
                    f"Auto-enrolled {enrolled} sequence(s) for quote {quote.quote_number}"
                )
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"Auto-enrollment failed for quote {quote.quote_number}: {e}")

        # Include email delivery details in response
        recent_logs = EmailLog.objects.filter(
            quote=quote,
            email_type='quote_send'
        ).order_by('-created_at')[:10]

        return Response({
            'message': message,
            'status': quote.status,
            'sent_date': str(quote.sent_date) if quote.sent_date else None,
            'email_details': [{
                'to_email': log.to_email,
                'from_email': log.from_email,
                'status': log.status,
                'sent_at': log.sent_at.isoformat() if log.sent_at else None,
                'email_log_id': str(log.id),
            } for log in recent_logs]
        })

    @action(detail=True, methods=['post'])
    def accept(self, request, pk=None):
        """Mark quote as accepted"""
        quote = self.get_object()
        quote.status = 'Accepted'
        quote.accepted_date = business_today()
        quote.save()

        # Create activity
        QuoteActivity.objects.create(
            quote=quote,
            user=request.user if request.user.is_authenticated else None,
            activity_type='Accepted',
            description=f'Quote {quote.quote_number} was accepted by {quote.company.name}'
        )

        return Response({'message': 'Quote marked as accepted'})

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        """Mark quote as rejected"""
        quote = self.get_object()
        quote.status = 'Rejected'
        quote.rejected_date = business_today()
        quote.save()

        # Create activity
        QuoteActivity.objects.create(
            quote=quote,
            user=request.user if request.user.is_authenticated else None,
            activity_type='Rejected',
            description=f'Quote {quote.quote_number} was rejected by {quote.company.name}'
        )

        return Response({'message': 'Quote marked as rejected'})

    @action(detail=True, methods=['post'])
    def add_attachment(self, request, pk=None):
        """Refused for now: uploaded files would sit on the web container's temporary disk.

        No MEDIA_ROOT or storage backend is configured and the service has no persistent
        disk, so a stored file disappears on the next deploy or restart. Re-enable this
        once uploads go to persistent storage.
        """
        self.get_object()  # 404 for an unknown quote, as before
        return Response(
            {
                'error': 'Quote attachments are not available yet: the server cannot keep '
                         'uploaded files. Send the file to the customer by email instead.',
                'code': 'attachments_unavailable',
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    @action(detail=True, methods=['get'])
    def pdf(self, request, pk=None):
        """Generate and download PDF for quote"""
        quote = self.get_object()
        # Quotations always use the owner-approved commercial design. The old
        # live flag is intentionally ignored so configuration cannot regress.
        response = self._build_quote_pdf_v2_response(quote, preview=False)
        raw_request = getattr(request, '_request', request)
        if (
            response.status_code == status.HTTP_200_OK
            and not getattr(raw_request, '_bmasia_suppress_pdf_activity', False)
        ):
            QuoteActivity.objects.create(
                quote=quote,
                user=request.user if request.user.is_authenticated else None,
                activity_type='Viewed',
                description=f'Quote {quote.quote_number} PDF generated and downloaded (commercial v2)'
            )
        return response

    @action(
        detail=True,
        methods=['get'],
        url_path='preview-pdf',
        permission_classes=[CommercialDocumentPreviewPermission],
    )
    def preview_pdf(self, request, pk=None):
        """Render the owner-approved v2 quotation preview without CRM writes."""
        from django.conf import settings
        if not settings.COMMERCIAL_DOCUMENT_V2_PREVIEW_ENABLED:
            return Response({'error': 'Commercial document v2 preview is disabled'}, status=status.HTTP_404_NOT_FOUND)
        return self._build_quote_pdf_v2_response(self.get_object(), preview=True)

    def _build_quote_pdf_v2_response(self, quote, *, preview):
        """HTTP adapter around the request-free v2 quotation renderer."""
        from django.conf import settings
        from crm_app.commercial_pdf import entity_profile_for
        from crm_app.quote_pdf_v2 import build_quote_pdf_v2

        try:
            entity = entity_profile_for(effective_billing_entity(quote))
        except ValueError as exc:
            return Response(
                {'error': str(exc), 'code': 'UNSUPPORTED_BILLING_ENTITY'},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        logo_path = os.path.join(
            settings.BASE_DIR, 'crm_app', 'static', 'crm_app', 'images', 'bmasia_logo.png'
        )
        pdf_data = build_quote_pdf_v2(
            quote,
            entity,
            logo_path,
            format_address_multiline=format_address_multiline,
            format_duration=_format_duration_from_months,
            preview=preview,
        )
        response = HttpResponse(pdf_data, content_type='application/pdf')
        filename = f"Quote_{quote.quote_number}.pdf"
        if preview:
            filename = f"PREVIEW_ONLY_{filename}"
            response['Content-Disposition'] = f'inline; filename="{filename}"'
            response['Cache-Control'] = 'private, no-store, max-age=0'
            response['Pragma'] = 'no-cache'
            response['X-Content-Type-Options'] = 'nosniff'
        else:
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    """ViewSet for AuditLog (read-only)"""
    queryset = AuditLog.objects.all()
    serializer_class = AuditLogSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    search_fields = ['user__username', 'model_name', 'action']
    ordering_fields = ['timestamp', 'action', 'model_name']
    ordering = ['-timestamp']
    filterset_fields = ['user', 'action', 'model_name', 'record_id']


def _sum_by_currency(items, amount):
    """Add up ``amount(item)`` per the item's own ``currency``, never across currencies.

    Returns ``[{'currency': 'THB', 'total': '110000.50'}, ...]`` sorted by currency, with totals as
    strings so no precision is lost (same shape as Company.active_contract_value_by_currency).
    A currency with no items is left out; an item without a currency is grouped under ''.
    """
    from decimal import Decimal
    totals = {}
    for item in items:
        value = amount(item)
        if value is None:
            continue
        currency = (getattr(item, 'currency', '') or '').upper()
        totals[currency] = totals.get(currency, Decimal('0')) + Decimal(str(value))
    return [
        {'currency': currency, 'total': str(totals[currency].quantize(Decimal('0.01')))}
        for currency in sorted(totals)
    ]


def _net_by_currency(added, subtracted):
    """Per-currency ``sum(added) - sum(subtracted)``; inputs are _sum_by_currency results."""
    from decimal import Decimal
    totals = {}
    for rows, sign in [(group, 1) for group in added] + [(subtracted, -1)]:
        for row in rows:
            totals[row['currency']] = totals.get(row['currency'], Decimal('0')) + sign * Decimal(row['total'])
    return [
        {'currency': currency, 'total': str(totals[currency].quantize(Decimal('0.01')))}
        for currency in sorted(totals)
    ]


def _single_total(by_currency):
    """The total when there is one currency, 0 when there is nothing, None when there are several."""
    if len(by_currency) > 1:
        return None
    return Decimal(by_currency[0]['total']) if by_currency else 0


class DashboardViewSet(viewsets.ViewSet):
    """ViewSet for dashboard statistics"""
    permission_classes = [IsAuthenticated]

    def _load_earliest_starts(self, contracts):
        """Evaluate `contracts` and look up, in one query, the earliest start of any contract
        of each company whose lifecycle _classify_lifecycle has to infer. Kept per request."""
        from django.db.models import Min
        earliest = self.__dict__.setdefault('_earliest_start', {})
        ids = {c.company_id for c in contracts
               if not c.lifecycle_type and not c.renewed_from_id} - set(earliest)
        if ids:
            earliest.update(
                Contract.objects.filter(company_id__in=ids).order_by()
                .values('company_id').annotate(first=Min('start_date'))
                .values_list('company_id', 'first'))
        return contracts

    def _classify_lifecycle(self, contract):
        """Classify contract lifecycle type with inference when lifecycle_type is blank."""
        if contract.lifecycle_type:
            return contract.lifecycle_type
        if contract.renewed_from_id:
            return 'renewal'
        # "Another contract of the company started earlier" is the same as "the company's
        # earliest contract started before this one" (start_date is never empty).
        earliest = self.__dict__.get('_earliest_start', {})
        if contract.company_id in earliest:
            if earliest[contract.company_id] < contract.start_date:
                return 'renewal'
            return 'new'
        if Contract.objects.filter(
            company=contract.company, start_date__lt=contract.start_date
        ).exists():
            return 'renewal'
        return 'new'

    @action(detail=False, methods=['get'])
    def stats(self, request):
        """Get dashboard statistics"""
        user = request.user

        # Base querysets
        companies = Company.objects.filter(is_active=True)
        # New business: second copies of a deal, renewals and cold prospecting leads are in none of these figures.
        opportunities = Opportunity.objects.counted().new_business()
        contracts = Contract.objects.filter(Contract.counts_as_active())
        tasks = Task.objects.all()
        invoices = Invoice.objects.all()

        # Entity filter (optional — filters all data by billing entity)
        billing_entity = request.query_params.get('billing_entity', '')
        if billing_entity:
            companies = companies.filter(billing_entity=billing_entity)
            opportunities = opportunities.filter(company__billing_entity=billing_entity)
            contracts = filter_document_entity(contracts, billing_entity)
            tasks = tasks.filter(company__billing_entity=billing_entity)
            invoices = filter_document_entity(invoices, billing_entity)

        # Apply role-based filtering
        if user.role == 'Sales':
            opportunities = opportunities.filter(owner=user)
            companies = companies.filter(opportunities__owner=user).distinct()
        elif user.role == 'Finance':
            pass  # Finance sees all financial data
        elif user.role in ['Tech', 'Music']:
            # Their own tasks and their team's. Task.department was removed as unused
            # (2026-02-10); a task's team is now the role of the person it is assigned to.
            tasks = tasks.filter(Q(assigned_to=user) | Q(assigned_to__role=user.role))
            companies = companies.filter(tasks__in=tasks).distinct()

        # The rows the per-item figures below read, with only the fields they read
        # (same filters and order as before; one query each).
        invoice_rows = list(invoices.only('id', 'status', 'due_date', 'total_amount', 'currency'))
        contract_rows = list(contracts.only('id', 'end_date', 'value', 'currency'))

        # Won and Lost deals stay active; the pipeline is what is still open.
        open_opportunities = opportunities.open()
        open_values = open_opportunities.value_by_currency()

        # Calculate statistics
        stats = {
            'total_companies': companies.count(),
            'active_opportunities': open_opportunities.count(),
            'opportunities_value': _single_total(open_values),
            'opportunities_value_by_currency': open_values,
            'active_contracts': contracts.count(),
            'contracts_value': contracts.aggregate(Sum('value'))['value__sum'] or 0,
            'overdue_tasks': tasks.overdue().count(),
            'overdue_invoices': sum(1 for invoice in invoice_rows if invoice.is_overdue),
            'pending_renewals': sum(1 for contract in contract_rows if contract.is_expiring_soon),
        }

        # Sales funnel stats
        stats.update({
            'contacted_count': opportunities.filter(stage='Contacted').count(),
            'quotation_count': opportunities.filter(stage='Quotation Sent').count(),
            'contract_count': opportunities.filter(stage='Contract Sent').count(),
            'won_count': opportunities.filter(stage='Won').count(),
            'lost_count': opportunities.filter(stage='Lost').count(),
        })

        # Monthly stats (Bangkok month)
        now = timezone.localtime()
        current_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        monthly_contracts = contracts.filter(start_date__gte=current_month)
        monthly_opportunities = opportunities.filter(created_at__gte=current_month)
        monthly_closed = opportunities.filter(
            actual_close_date__gte=current_month,
            stage='Won'
        )

        stats.update({
            'monthly_revenue': monthly_contracts.aggregate(Sum('value'))['value__sum'] or 0,
            'monthly_new_opportunities': monthly_opportunities.count(),
            'monthly_closed_deals': monthly_closed.count(),
        })

        # --- Enhanced stats for Business Health Snapshot ---

        # Win rate
        won = stats['won_count']
        lost = stats['lost_count']
        stats['win_rate'] = round((won / (won + lost) * 100), 1) if (won + lost) > 0 else 0

        # Previous month comparison
        prev_month_start = (current_month - timedelta(days=1)).replace(day=1)
        prev_month_contracts = contracts.filter(
            start_date__gte=prev_month_start, start_date__lt=current_month
        )
        stats['previous_month_revenue'] = prev_month_contracts.aggregate(
            Sum('value')
        )['value__sum'] or 0

        # Previous month win rate
        prev_won = opportunities.filter(
            stage='Won', actual_close_date__gte=prev_month_start,
            actual_close_date__lt=current_month
        ).count()
        prev_lost = opportunities.filter(
            stage='Lost', actual_close_date__gte=prev_month_start,
            actual_close_date__lt=current_month
        ).count()
        stats['previous_win_rate'] = round(
            (prev_won / (prev_won + prev_lost) * 100), 1
        ) if (prev_won + prev_lost) > 0 else 0

        # Overdue invoice total amount
        stats['total_overdue_amount'] = sum(
            float(inv.total_amount) for inv in invoice_rows if inv.is_overdue
        )

        # Pending renewal total value
        stats['pending_renewal_value'] = sum(
            float(c.value) for c in contract_rows if c.is_expiring_soon and c.value
        )

        # Pipeline stages with values
        pipeline_stages = {}
        for stage_name in ['Contacted', 'Quotation Sent', 'Contract Sent', 'Won', 'Lost']:
            stage_opps = opportunities.filter(stage=stage_name)
            stage_values = stage_opps.value_by_currency()
            stage_total = _single_total(stage_values)
            pipeline_stages[stage_name] = {
                'count': stage_opps.count(),
                # Null when the stage holds deals in more than one currency.
                'value': None if stage_total is None else float(stage_total),
                'value_by_currency': stage_values,
            }
        stats['pipeline_stages'] = pipeline_stages

        # --- Revenue breakdown (New / Renewal / Churn) ---
        from decimal import Decimal
        new_revenue = Decimal('0')
        renewal_revenue = Decimal('0')
        new_contracts = []
        renewal_contracts = []
        for c in self._load_earliest_starts(monthly_contracts):
            ltype = self._classify_lifecycle(c)
            val = c.value or Decimal('0')
            if ltype == 'new':
                new_revenue += val
                new_contracts.append(c)
            elif ltype in ('renewal', 'addon'):
                renewal_revenue += val
                renewal_contracts.append(c)

        # Churn: contracts ending this month with no successor
        next_month = (current_month + timedelta(days=32)).replace(day=1)
        renewed_contract_ids = set(
            Contract.objects.filter(renewed_from__isnull=False)
            .values_list('renewed_from_id', flat=True)
        )
        churned_qs = Contract.objects.filter(
            end_date__gte=current_month.date(),
            end_date__lt=next_month.date(),
            status__in=['Expired', 'Cancelled']
        ).exclude(id__in=renewed_contract_ids)
        if billing_entity:
            churned_qs = filter_document_entity(churned_qs, billing_entity)
        churned_revenue = sum(float(c.value or 0) for c in churned_qs)
        churned_count = churned_qs.count()

        stats.update({
            'new_revenue': float(new_revenue),
            'renewal_revenue': float(renewal_revenue),
            'churned_revenue': churned_revenue,
            'churned_count': churned_count,
            'net_revenue': float(new_revenue + renewal_revenue) - churned_revenue,
        })

        # --- Revenue trend (last 6 months) with breakdown ---
        revenue_trend = []
        for i in range(5, -1, -1):
            month_date = (now - timedelta(days=i * 30)).replace(day=1)
            m_start = month_date.replace(hour=0, minute=0, second=0, microsecond=0)
            m_next = (m_start + timedelta(days=32)).replace(day=1)

            # Contracts starting this month (new + renewal revenue)
            started_qs = contracts.filter(
                start_date__gte=m_start.date(),
                start_date__lt=m_next.date()
            )
            m_new = 0.0
            m_renewal = 0.0
            m_new_contracts = []
            m_renewal_contracts = []
            for c in self._load_earliest_starts(started_qs):
                ltype = self._classify_lifecycle(c)
                val = float(c.value or 0)
                if ltype == 'new':
                    m_new += val
                    m_new_contracts.append(c)
                else:
                    m_renewal += val
                    m_renewal_contracts.append(c)

            # Contracts ending this month without renewal (churn)
            ended_qs = Contract.objects.filter(
                end_date__gte=m_start.date(),
                end_date__lt=m_next.date(),
                status__in=['Expired', 'Cancelled']
            ).exclude(id__in=renewed_contract_ids)
            if billing_entity:
                ended_qs = filter_document_entity(ended_qs, billing_entity)
            m_churn = sum(float(c.value or 0) for c in ended_qs)

            # The same month per currency (each contract's own currency, never added across).
            contract_value = lambda c: c.value or 0  # noqa: E731
            m_new_by = _sum_by_currency(m_new_contracts, contract_value)
            m_renewal_by = _sum_by_currency(m_renewal_contracts, contract_value)
            m_churn_by = _sum_by_currency(ended_qs, contract_value)
            m_revenue_by = _net_by_currency([m_new_by, m_renewal_by], [])
            m_net_by = _net_by_currency([m_new_by, m_renewal_by], m_churn_by)
            month_currencies = sorted({row['currency'] for row in m_revenue_by + m_churn_by})

            def _total(rows, currency):
                return next((row['total'] for row in rows if row['currency'] == currency), '0.00')

            revenue_trend.append({
                'month': m_start.strftime('%b'),
                'revenue': m_new + m_renewal,
                'new_revenue': m_new,
                'renewal_revenue': m_renewal,
                'churned_revenue': m_churn,
                'net_revenue': m_new + m_renewal - m_churn,
                'by_currency': [
                    {
                        'currency': currency,
                        'revenue': _total(m_revenue_by, currency),
                        'new_revenue': _total(m_new_by, currency),
                        'renewal_revenue': _total(m_renewal_by, currency),
                        'churned_revenue': _total(m_churn_by, currency),
                        'net_revenue': _total(m_net_by, currency),
                    }
                    for currency in month_currencies
                ],
            })
        stats['revenue_trend'] = revenue_trend

        # --- The same money totals per currency ---
        # The fields above add contract values and invoice amounts of every currency together
        # (they are kept unchanged for existing readers). These say how much is in each currency.
        # Opportunities have no currency of their own, so their values are not split here.
        contract_value = lambda c: c.value or 0  # noqa: E731
        new_by = _sum_by_currency(new_contracts, contract_value)
        renewal_by = _sum_by_currency(renewal_contracts, contract_value)
        churned_by = _sum_by_currency(churned_qs, contract_value)
        stats.update({
            'contracts_value_by_currency': _sum_by_currency(contract_rows, contract_value),
            'monthly_revenue_by_currency': _sum_by_currency(monthly_contracts, contract_value),
            'previous_month_revenue_by_currency': _sum_by_currency(prev_month_contracts, contract_value),
            'total_overdue_amount_by_currency': _sum_by_currency(
                [inv for inv in invoice_rows if inv.is_overdue], lambda inv: inv.total_amount
            ),
            'pending_renewal_value_by_currency': _sum_by_currency(
                [c for c in contract_rows if c.is_expiring_soon and c.value], contract_value
            ),
            'new_revenue_by_currency': new_by,
            'renewal_revenue_by_currency': renewal_by,
            'churned_revenue_by_currency': churned_by,
            'net_revenue_by_currency': _net_by_currency([new_by, renewal_by], churned_by),
        })

        serializer = DashboardStatsSerializer(stats)
        return Response(serializer.data)


class ActionCenterViewSet(viewsets.ViewSet):
    """Today page: prioritized feed of items needing attention."""
    permission_classes = [IsAuthenticated]

    def _load_primary_contacts(self, companies):
        """Look up the contact of many companies at once (two queries, not two per item).

        Same rule as before: the company's first active primary contact by name, else its
        first active contact by name; among equal names, the lowest id. Kept for the rest of
        this request.
        """
        cache = self.__dict__.setdefault('_primary_contacts', {})
        ids = {company.pk for company in companies if company is not None} - set(cache)
        if not ids:
            return
        found = {}
        # By name, then id, so that two contacts with the same name never swap between requests.
        for contact in Contact.objects.filter(company_id__in=ids, is_primary=True,
                                              is_active=True).order_by('name', 'pk'):
            found.setdefault(contact.company_id, contact)
        missing = ids - set(found)
        if missing:
            for contact in Contact.objects.filter(company_id__in=missing,
                                                  is_active=True).order_by('name', 'pk'):
                found.setdefault(contact.company_id, contact)
        for pk in ids:
            cache[pk] = found.get(pk)

    def _with_contacts(self, rows):
        """The rows as a list, with their companies' contacts loaded in one go."""
        rows = list(rows)
        self._load_primary_contacts(row.company for row in rows)
        return rows

    def _get_primary_contact(self, company):
        """Get primary contact for a company, fallback to first active."""
        if company is None:
            return None  # contacts always belong to a company
        self._load_primary_contacts([company])
        return self._primary_contacts[company.pk]

    def _contact_dict(self, contact):
        if not contact:
            return {'contact_name': None, 'contact_email': None, 'contact_phone': None}
        return {
            'contact_name': contact.name,
            'contact_email': contact.email,
            'contact_phone': contact.phone or None,
        }

    def list(self, request):
        user = request.user
        now = timezone.now()
        # The business day in Bangkok, not the UTC date.
        today = timezone.localdate()
        tomorrow = today + timedelta(days=1)
        day_after_tomorrow = today + timedelta(days=2)
        week_end = today + timedelta(days=7)
        two_weeks = today + timedelta(days=14)
        sixty_days = today + timedelta(days=60)
        stale_threshold = now - timedelta(days=14)

        items = []

        # --- Helper: role-based task filter ---
        task_qs = Task.objects.select_related('company', 'assigned_to', 'related_contact')
        if user.role == 'Sales':
            task_qs = task_qs.filter(assigned_to=user)

        # --- OVERDUE TASKS (the shared rule: open, due on an earlier Bangkok day) ---
        for t in self._with_contacts(task_qs.overdue(today)):
            days = (today - timezone.localdate(t.due_date)).days
            contact = t.related_contact or self._get_primary_contact(t.company)
            items.append({
                'id': str(t.id), 'type': 'task', 'urgency': 'overdue',
                'title': t.title, 'subtitle': t.company.name if t.company else '',
                **self._contact_dict(contact),
                'time_context': f'{days} day{"s" if days != 1 else ""} overdue',
                'priority': t.priority, 'amount': None, 'currency': None,
                'link_url': '/tasks', 'link_id': str(t.id),
                'meta': {
                    'task_type': t.task_type,
                    'assigned_to': t.assigned_to.get_full_name() if t.assigned_to else None,
                },
            })

        # --- OVERDUE INVOICES ---
        overdue_invoices = Invoice.objects.filter(
            status__in=['Sent', 'Overdue'], due_date__lt=today
        ).select_related('company')
        for inv in self._with_contacts(overdue_invoices):
            company = inv.company
            contact = self._get_primary_contact(company) if company else None
            items.append({
                'id': str(inv.id), 'type': 'invoice', 'urgency': 'overdue',
                'title': f'Invoice {inv.invoice_number}',
                'subtitle': company.name if company else '',
                **self._contact_dict(contact),
                'time_context': f'{inv.days_overdue} day{"s" if inv.days_overdue != 1 else ""} overdue',
                'priority': 'High' if inv.days_overdue > 30 else 'Medium',
                'amount': float(inv.total_amount), 'currency': inv.currency,
                'link_url': '/invoices', 'link_id': str(inv.id),
                'meta': {'status': inv.status},
            })

        # --- STALE OPPORTUNITIES ---
        stale_opps = Opportunity.objects.open().filter(
            Q(follow_up_date__lt=today) |
            Q(follow_up_date__isnull=True, updated_at__lt=stale_threshold)
        ).select_related('company', 'owner')
        if user.role == 'Sales':
            stale_opps = stale_opps.filter(owner=user)

        for opp in self._with_contacts(stale_opps):
            contact = self._get_primary_contact(opp.company) if opp.company else None
            ref_date = opp.follow_up_date if opp.follow_up_date else opp.updated_at.date()
            days_stale = (today - ref_date).days
            items.append({
                'id': str(opp.id), 'type': 'opportunity', 'urgency': 'overdue',
                'title': opp.name, 'subtitle': f'{opp.company.name} — {opp.stage}' if opp.company else opp.stage,
                **self._contact_dict(contact),
                'time_context': f'No activity for {days_stale} days',
                'priority': 'High',
                'amount': float(opp.expected_value) if opp.expected_value else None,
                'currency': None,
                'link_url': '/opportunities', 'link_id': str(opp.id),
                'meta': {'stage': opp.stage, 'owner': opp.owner.get_full_name() if opp.owner else None},
            })

        # --- TASKS DUE TODAY & TOMORROW (Bangkok days, including earlier today) ---
        for t in self._with_contacts(task_qs.open().filter(
                due_date__gte=start_of_local_day(today),
                due_date__lt=start_of_local_day(today + timedelta(days=2)))):
            is_today = timezone.localdate(t.due_date) == today
            contact = t.related_contact or self._get_primary_contact(t.company)
            items.append({
                'id': str(t.id), 'type': 'task', 'urgency': 'today',
                'title': t.title, 'subtitle': t.company.name if t.company else '',
                **self._contact_dict(contact),
                'time_context': 'Due today' if is_today else 'Due tomorrow',
                'priority': t.priority, 'amount': None, 'currency': None,
                'link_url': '/tasks', 'link_id': str(t.id),
                'meta': {
                    'task_type': t.task_type,
                    'assigned_to': t.assigned_to.get_full_name() if t.assigned_to else None,
                },
            })

        # --- INVOICES DUE THIS WEEK ---
        for inv in self._with_contacts(Invoice.objects.filter(
            status='Sent', due_date__gte=today, due_date__lte=week_end
        ).select_related('company')):
            company = inv.company
            contact = self._get_primary_contact(company) if company else None
            days_until = (inv.due_date - today).days
            items.append({
                'id': str(inv.id), 'type': 'invoice', 'urgency': 'today',
                'title': f'Invoice {inv.invoice_number}',
                'subtitle': company.name if company else '',
                **self._contact_dict(contact),
                'time_context': 'Due today' if days_until == 0 else f'Due in {days_until} day{"s" if days_until != 1 else ""}',
                'priority': 'Medium', 'amount': float(inv.total_amount), 'currency': inv.currency,
                'link_url': '/invoices', 'link_id': str(inv.id),
                'meta': {'status': inv.status},
            })

        # --- CONTRACTS EXPIRING WITHIN 60 DAYS ---
        for c in self._with_contacts(Contract.objects.filter(
            status='Active', end_date__gte=today, end_date__lte=sixty_days
        ).select_related('company')):
            contact_name = c.customer_signatory_name
            contact = None
            if not contact_name and c.company:
                contact = self._get_primary_contact(c.company)
            days_until = (c.end_date - today).days
            items.append({
                'id': str(c.id), 'type': 'contract', 'urgency': 'upcoming',
                'title': f'Contract {c.contract_number}',
                'subtitle': c.company.name if c.company else '',
                **(self._contact_dict(contact) if contact else {
                    'contact_name': contact_name or None,
                    'contact_email': None, 'contact_phone': None,
                }),
                'time_context': f'Expires in {days_until} day{"s" if days_until != 1 else ""}',
                'priority': 'High' if days_until <= 30 else 'Medium',
                'amount': float(c.value) if c.value else None,
                'currency': c.currency,
                'link_url': '/contracts', 'link_id': str(c.id),
                'meta': {'auto_renew': c.auto_renew},
            })

        # --- TASKS DUE THIS WEEK (not today/tomorrow) ---
        for t in self._with_contacts(task_qs.open().filter(
                due_date__gte=start_of_local_day(today + timedelta(days=2)),
                due_date__lt=start_of_local_day(today + timedelta(days=8)))):
            days_until = (timezone.localdate(t.due_date) - today).days
            contact = t.related_contact or self._get_primary_contact(t.company)
            items.append({
                'id': str(t.id), 'type': 'task', 'urgency': 'upcoming',
                'title': t.title, 'subtitle': t.company.name if t.company else '',
                **self._contact_dict(contact),
                'time_context': f'Due in {days_until} days',
                'priority': t.priority, 'amount': None, 'currency': None,
                'link_url': '/tasks', 'link_id': str(t.id),
                'meta': {
                    'task_type': t.task_type,
                    'assigned_to': t.assigned_to.get_full_name() if t.assigned_to else None,
                },
            })

        # --- UPCOMING OPPORTUNITY FOLLOW-UPS ---
        upcoming_opps = Opportunity.objects.open().filter(
            follow_up_date__gte=today, follow_up_date__lte=two_weeks
        ).select_related('company', 'owner')
        if user.role == 'Sales':
            upcoming_opps = upcoming_opps.filter(owner=user)

        for opp in self._with_contacts(upcoming_opps):
            contact = self._get_primary_contact(opp.company) if opp.company else None
            days_until = (opp.follow_up_date - today).days
            items.append({
                'id': str(opp.id), 'type': 'opportunity', 'urgency': 'upcoming',
                'title': opp.name, 'subtitle': f'{opp.company.name} — {opp.stage}' if opp.company else opp.stage,
                **self._contact_dict(contact),
                'time_context': 'Follow up today' if days_until == 0 else f'Follow up in {days_until} day{"s" if days_until != 1 else ""}',
                'priority': 'Medium',
                'amount': float(opp.expected_value) if opp.expected_value else None,
                'currency': None,
                'link_url': '/opportunities', 'link_id': str(opp.id),
                'meta': {'stage': opp.stage, 'owner': opp.owner.get_full_name() if opp.owner else None},
            })

        # Sort: overdue first (oldest first), then today, then upcoming
        urgency_order = {'overdue': 0, 'today': 1, 'upcoming': 2}
        items.sort(key=lambda x: urgency_order.get(x['urgency'], 9))

        # Build summary
        summary = {
            'overdue_count': sum(1 for i in items if i['urgency'] == 'overdue'),
            'today_count': sum(1 for i in items if i['urgency'] == 'today'),
            'upcoming_count': sum(1 for i in items if i['urgency'] == 'upcoming'),
            'expiring_count': sum(1 for i in items if i['type'] == 'contract'),
        }

        return Response({'items': items, 'summary': summary})


class AuthViewSet(viewsets.ViewSet):
    """ViewSet for authentication"""
    permission_classes = [AllowAny]

    def get_permissions(self):
        # These actions are routed by hand with as_view({...}) in urls.py, which
        # ignores the per-action permission_classes given to @action, so the
        # class-level AllowAny would otherwise apply to `me` as well.
        if self.action == 'me':
            return [IsAuthenticated()]
        return super().get_permissions()

    def get_throttles(self):
        # Login checks a password, so it gets the dedicated login rate limits
        # on top of the defaults. Other auth actions keep the defaults only.
        throttles = super().get_throttles()
        if self.action == 'login':
            from .login_throttle import LOGIN_THROTTLE_CLASSES
            throttles += [throttle() for throttle in LOGIN_THROTTLE_CLASSES]
        return throttles

    @action(detail=False, methods=['post'], permission_classes=[AllowAny])
    def login(self, request):
        """User login"""
        serializer = LoginSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)

        user = serializer.validated_data['user']
        login(request, user)

        # Create JWT tokens
        refresh = RefreshToken.for_user(user)
        access = refresh.access_token

        # Log login action
        AuditLog.objects.create(
            user=user,
            action='LOGIN',
            model_name='User',
            record_id=str(user.pk),
            ip_address=self.get_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', ''),
        )

        return Response({
            'access': str(access),
            'refresh': str(refresh),
            'user': UserSerializer(user).data
        })
    
    @action(detail=False, methods=['post'], permission_classes=[AllowAny])
    def refresh(self, request):
        """Refresh JWT token"""
        try:
            refresh_token = request.data.get('refresh')
            if not refresh_token:
                return Response(
                    {'error': 'Refresh token is required'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            refresh = RefreshToken(refresh_token)
            access = refresh.access_token

            return Response({
                'access': str(access)
            })
        except Exception as e:
            return Response(
                {'error': 'Invalid refresh token'},
                status=status.HTTP_401_UNAUTHORIZED
            )

    @action(detail=False, methods=['get'], permission_classes=[IsAuthenticated])
    def me(self, request):
        """Get current user info"""
        return Response(UserSerializer(request.user).data)

    @action(detail=False, methods=['post'], permission_classes=[AllowAny])
    def logout(self, request):
        """User logout"""
        try:
            refresh_token = request.data.get('refresh')
            if refresh_token:
                # Try to blacklist the refresh token if blacklisting is available
                token = RefreshToken(refresh_token)
                # Only attempt blacklisting if the token_blacklist app is available
                if hasattr(token, 'blacklist'):
                    try:
                        token.blacklist()
                    except Exception:
                        # Blacklisting failed (probably missing database tables), continue anyway
                        pass
        except Exception:
            pass  # Continue with logout even if token handling fails

        if request.user.is_authenticated:
            # Log logout action
            AuditLog.objects.create(
                user=request.user,
                action='LOGOUT',
                model_name='User',
                record_id=str(request.user.pk),
                ip_address=self.get_client_ip(request),
                user_agent=request.META.get('HTTP_USER_AGENT', ''),
            )

            logout(request)

        return Response({'message': 'Logged out successfully'})
    
    def get_client_ip(self, request):
        """Get client IP address"""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip


# ============================================================================
# CAMPAIGN API ENDPOINTS
# ============================================================================

class CampaignViewSet(BaseModelViewSet):
    """ViewSet for EmailCampaign management"""
    from .serializers import EmailCampaignSerializer, EmailCampaignDetailSerializer, CampaignRecipientSerializer
    from .models import EmailCampaign, CampaignRecipient, Contact

    queryset = EmailCampaign.objects.all()
    serializer_class = EmailCampaignSerializer
    search_fields = ['name', 'subject', 'campaign_type']
    ordering_fields = ['created_at', 'scheduled_send_date', 'actual_send_date', 'audience_count', 'total_sent']
    ordering = ['-created_at']
    filterset_fields = ['campaign_type', 'status', 'send_immediately']

    def get_serializer_class(self):
        """Use detail serializer for retrieve action"""
        from .serializers import EmailCampaignDetailSerializer
        if self.action == 'retrieve':
            return EmailCampaignDetailSerializer
        return super().get_serializer_class()

    def get_queryset(self):
        """Optimize queryset with select_related"""
        queryset = super().get_queryset()
        if self.action == 'retrieve':
            queryset = queryset.prefetch_related('recipients__contact__company')
        return queryset

    def create(self, request, *args, **kwargs):
        """
        Create campaign and handle contact_ids for recipients
        """
        from .models import CampaignRecipient, Contact
        from django.db import transaction
        import copy

        # Extract contact_ids from request data (not a model field)
        # Create mutable copy of request.data to avoid modifying original QueryDict
        data = copy.deepcopy(dict(request.data))
        contact_ids = data.get('contact_ids', [])

        # Create campaign using parent create method
        response = super().create(request, *args, **kwargs)
        campaign = self.queryset.get(id=response.data['id'])

        # Create campaign recipients from contact_ids
        if contact_ids:
            with transaction.atomic():
                for contact_id in contact_ids:
                    try:
                        contact = Contact.objects.get(id=contact_id, is_active=True)
                        CampaignRecipient.objects.create(
                            campaign=campaign,
                            contact=contact,
                            status='pending'
                        )
                    except Contact.DoesNotExist:
                        pass

                # Update audience_count
                campaign.audience_count = campaign.recipients.count()
                campaign.save(update_fields=['audience_count'])

        self.log_action('CREATE', campaign, {'recipients_count': len(contact_ids)})

        return response

    @action(detail=True, methods=['post'])
    def send(self, request, pk=None):
        """
        POST /api/v1/campaigns/{id}/send/
        Send campaign to all recipients
        """
        from .models import CampaignRecipient, Contact, EmailLog
        from .services.email_service import EmailService
        from django.db import transaction

        campaign = self.get_object()
        email_service = EmailService()

        # Validate campaign can be sent
        if campaign.status == 'sent':
            return Response(
                {'error': 'Campaign has already been sent'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if campaign.status == 'cancelled':
            return Response(
                {'error': 'Cannot send cancelled campaign'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get or create recipients based on target_audience or manually selected contacts
        recipient_contact_ids = request.data.get('recipient_ids', [])

        if not campaign.recipients.exists() and recipient_contact_ids:
            # Create recipients from provided contact IDs
            for contact_id in recipient_contact_ids:
                try:
                    contact = Contact.objects.get(id=contact_id, is_active=True)
                    CampaignRecipient.objects.get_or_create(
                        campaign=campaign,
                        contact=contact,
                        defaults={'status': 'pending'}
                    )
                except Contact.DoesNotExist:
                    pass

        # Get all pending recipients
        pending_recipients = campaign.recipients.filter(status='pending')

        if not pending_recipients.exists():
            return Response(
                {'error': 'No pending recipients to send to'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Update campaign status
        campaign.status = 'sending'
        campaign.actual_send_date = timezone.now()
        campaign.save()

        # Send emails to each recipient
        sent_count = 0
        failed_count = 0

        for recipient in pending_recipients:
            try:
                # Prepare email context
                context = {
                    'company_name': recipient.contact.company.name if recipient.contact.company else '',
                    'contact_name': recipient.contact.name,
                    'contact_email': recipient.contact.email,
                }

                # Render body with context if needed
                if campaign.template:
                    # Use template if specified
                    from .services.email_service import EmailService
                    body = EmailService().render_template(campaign.template, context)
                else:
                    # No template - extract custom body from target_audience JSON
                    # For Phase 1, campaigns store custom content in target_audience.custom_body
                    if campaign.target_audience and isinstance(campaign.target_audience, dict):
                        body = campaign.target_audience.get('custom_body', campaign.subject)
                    else:
                        body = campaign.subject

                # Send email
                success, message = email_service.send_email(
                    to_email=recipient.contact.email,
                    subject=campaign.subject,
                    body=body,
                    sender_email=campaign.sender_email or request.user.email,
                    request=request
                )

                if success:
                    recipient.mark_as_sent()
                    sent_count += 1
                else:
                    recipient.mark_as_failed(message)
                    failed_count += 1

            except Exception as e:
                recipient.mark_as_failed(str(e))
                failed_count += 1

        # Update campaign analytics
        campaign.update_analytics()
        campaign.status = 'sent'
        campaign.save()

        self.log_action('UPDATE', campaign, {
            'action': 'Campaign sent',
            'sent_count': sent_count,
            'failed_count': failed_count
        })

        return Response({
            'message': f'Campaign sent to {sent_count} recipients',
            'sent_count': sent_count,
            'failed_count': failed_count,
            'status': campaign.status
        })

    @action(detail=True, methods=['post'])
    def test(self, request, pk=None):
        """
        POST /api/v1/campaigns/{id}/test/
        Send test email to specified addresses
        """
        from .services.email_service import EmailService

        campaign = self.get_object()
        test_emails = request.data.get('test_emails', [])

        if not test_emails:
            return Response(
                {'error': 'No test email addresses provided'},
                status=status.HTTP_400_BAD_REQUEST
            )

        email_service = EmailService()
        results = []

        for email in test_emails:
            success, message = email_service.send_email(
                to_email=email,
                subject=f"[TEST] {campaign.subject}",
                body=campaign.body,
                sender_email=campaign.sender_email or request.user.email,
                request=request
            )
            results.append({
                'email': email,
                'success': success,
                'message': message
            })

        return Response({
            'message': 'Test emails sent',
            'results': results
        })

    @action(detail=True, methods=['get'])
    def recipients(self, request, pk=None):
        """
        GET /api/v1/campaigns/{id}/recipients/
        Get campaign recipients with pagination
        """
        from .serializers import CampaignRecipientSerializer

        campaign = self.get_object()
        recipients = campaign.recipients.select_related('contact__company', 'email_log').all()

        # Apply pagination
        page = self.paginate_queryset(recipients)
        if page is not None:
            serializer = CampaignRecipientSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = CampaignRecipientSerializer(recipients, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def add_recipients(self, request, pk=None):
        """
        POST /api/v1/campaigns/{id}/add_recipients/
        Add contacts as campaign recipients
        """
        from .models import CampaignRecipient, Contact

        campaign = self.get_object()
        contact_ids = request.data.get('contact_ids', [])

        if not contact_ids:
            return Response(
                {'error': 'No contact IDs provided'},
                status=status.HTTP_400_BAD_REQUEST
            )

        added_count = 0
        skipped_count = 0

        for contact_id in contact_ids:
            try:
                contact = Contact.objects.get(
                    id=contact_id,
                    is_active=True,
                    receives_notifications=True
                )
                _, created = CampaignRecipient.objects.get_or_create(
                    campaign=campaign,
                    contact=contact,
                    defaults={'status': 'pending'}
                )
                if created:
                    added_count += 1
                else:
                    skipped_count += 1
            except Contact.DoesNotExist:
                skipped_count += 1

        # Update audience count
        campaign.audience_count = campaign.recipients.count()
        campaign.save()

        return Response({
            'message': f'Added {added_count} recipients',
            'added_count': added_count,
            'skipped_count': skipped_count,
            'total_recipients': campaign.audience_count
        })

    @action(detail=True, methods=['post'])
    def pause(self, request, pk=None):
        """
        POST /api/v1/campaigns/{id}/pause/
        Pause a scheduled campaign
        """
        campaign = self.get_object()

        if campaign.status not in ['scheduled', 'sending']:
            return Response(
                {'error': 'Can only pause scheduled or sending campaigns'},
                status=status.HTTP_400_BAD_REQUEST
            )

        campaign.status = 'paused'
        campaign.save()

        self.log_action('UPDATE', campaign, {
            'action': 'Campaign paused'
        })

        return Response({
            'message': 'Campaign paused',
            'status': campaign.status
        })

    @action(detail=True, methods=['post'])
    def resume(self, request, pk=None):
        """
        POST /api/v1/campaigns/{id}/resume/
        Resume a paused campaign
        """
        campaign = self.get_object()

        if campaign.status != 'paused':
            return Response(
                {'error': 'Can only resume paused campaigns'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Resume to appropriate status
        if campaign.scheduled_send_date:
            campaign.status = 'scheduled'
        else:
            campaign.status = 'draft'
        campaign.save()

        self.log_action('UPDATE', campaign, {
            'action': 'Campaign resumed'
        })

        return Response({
            'message': 'Campaign resumed',
            'status': campaign.status
        })

    @action(detail=True, methods=['post'])
    def schedule(self, request, pk=None):
        """
        POST /api/v1/campaigns/{id}/schedule/
        Schedule campaign for future sending
        """
        campaign = self.get_object()
        scheduled_date = request.data.get('scheduled_send_date')

        if not scheduled_date:
            return Response(
                {'error': 'scheduled_send_date is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Parse and validate date
        try:
            from dateutil import parser
            scheduled_dt = parser.parse(scheduled_date)
            if scheduled_dt < timezone.now():
                return Response(
                    {'error': 'Scheduled date must be in the future'},
                    status=status.HTTP_400_BAD_REQUEST
                )
        except:
            return Response(
                {'error': 'Invalid date format'},
                status=status.HTTP_400_BAD_REQUEST
            )

        campaign.scheduled_send_date = scheduled_dt
        campaign.status = 'scheduled'
        campaign.send_immediately = False
        campaign.save()

        self.log_action('UPDATE', campaign, {
            'action': 'Campaign scheduled',
            'scheduled_send_date': str(scheduled_dt)
        })

        return Response({
            'message': 'Campaign scheduled',
            'scheduled_send_date': campaign.scheduled_send_date,
            'status': campaign.status
        })


# ============================================================================
# AUTOMATION API ENDPOINTS
# ============================================================================

class AutomationViewSet(viewsets.ViewSet):
    """
    ViewSet for email automation status and manual triggering
    """
    permission_classes = [IsAuthenticated]  # hardened 2026-07-02: was AllowAny — anon could trigger real customer emails via test-run

    @action(detail=False, methods=['get'], url_path='status')
    def get_status(self, request):
        """
        GET /api/v1/automation/status/
        Returns automation status, schedule, and recent statistics
        """
        from .models import EmailLog
        from datetime import datetime, timedelta

        # Calculate next run (cron: 0 2 * * * = daily at 2:00 AM UTC)
        now = timezone.now()
        next_run = now.replace(hour=2, minute=0, second=0, microsecond=0)
        if now.hour >= 2:
            next_run += timedelta(days=1)

        # Get last run from most recent EmailLog
        last_email = EmailLog.objects.filter(
            email_type__in=['renewal', 'payment', 'quarterly']
        ).order_by('-sent_at').first()
        last_run = last_email.sent_at if last_email else None

        # Calculate statistics for last 7 days
        seven_days_ago = now - timedelta(days=7)
        recent_stats = {
            'renewal_sent': EmailLog.objects.filter(
                email_type='renewal',
                status='sent',
                sent_at__gte=seven_days_ago
            ).count(),
            'payment_sent': EmailLog.objects.filter(
                email_type='payment',
                status='sent',
                sent_at__gte=seven_days_ago
            ).count(),
            'quarterly_sent': EmailLog.objects.filter(
                email_type='quarterly',
                status='sent',
                sent_at__gte=seven_days_ago
            ).count(),
        }
        recent_stats['total_sent_last_7_days'] = sum(recent_stats.values())

        return Response({
            'enabled': True,  # Cron job is active on Render
            'cron_schedule': '0 2 * * *',  # Daily at 2 AM UTC
            'cron_description': 'Daily at 9:00 AM Bangkok time',
            'last_run': last_run.isoformat() if last_run else None,
            'next_run': next_run.isoformat(),
            'recent_stats': recent_stats,
        })

    @action(detail=False, methods=['post'], url_path='test-run', permission_classes=[AdminOnWebsite])
    def test_run(self, request):
        """
        POST /api/v1/automation/test-run/
        Body: { "type": "renewal|payment|quarterly|all", "dry_run": true }
        Manually trigger email automation
        """
        import subprocess
        import sys

        email_type = request.data.get('type', 'all')
        from django.conf import settings
        dry_run = request.data.get('dry_run', True)
        if isinstance(dry_run, str):
            dry_run = dry_run.strip().lower() not in ('false', '0', 'no', 'off')
        if not dry_run and not getattr(settings, 'EMAIL_AUTOMATION_MANUAL_SEND_ENABLED', False):
            return Response(
                {'error': 'Sending from the test run is switched off (EMAIL_AUTOMATION_MANUAL_SEND_ENABLED). '
                          'Run it with dry_run to see what would be sent.', 'code': 'manual_send_disabled'},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Validate type
        valid_types = ['all', 'renewal', 'payment', 'quarterly']
        if email_type not in valid_types:
            return Response(
                {'error': f'Invalid type. Must be one of: {", ".join(valid_types)}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Build command
        cmd = [
            sys.executable,
            'manage.py',
            'send_emails',
            '--type', email_type,
            '--force'  # Force to run outside business hours
        ]
        if dry_run:
            cmd.append('--dry-run')

        try:
            # Run command
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=60,
                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            )

            return Response({
                'success': result.returncode == 0,
                'dry_run': dry_run,
                'type': email_type,
                'output': result.stdout,
                'error': result.stderr if result.returncode != 0 else None,
            })
        except subprocess.TimeoutExpired:
            return Response(
                {'error': 'Command timed out after 60 seconds'},
                status=status.HTTP_408_REQUEST_TIMEOUT
            )
        except Exception as e:
            return Response(
                {'error': internal_error_text(request, e, 'Failed to run command')},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['get'], url_path='recent-emails')
    def recent_emails(self, request):
        """
        GET /api/v1/automation/recent-emails/
        Returns last 20 automated emails sent
        """
        from .models import EmailLog

        # Get recent automated emails (exclude manual/test)
        emails = EmailLog.objects.filter(
            email_type__in=['renewal', 'payment', 'quarterly']
        ).select_related(
            'company', 'contact', 'contract', 'invoice'
        ).order_by('-sent_at')[:20]

        # Serialize
        results = []
        for email in emails:
            results.append({
                'id': str(email.id),
                'date': email.sent_at.isoformat() if email.sent_at else email.created_at.isoformat(),
                'type': email.get_email_type_display(),
                'type_code': email.email_type,
                'recipients': email.to_email,
                'status': email.get_status_display(),
                'status_code': email.status,
                'subject': email.subject,
                'company': email.company.name if email.company else None,
                'contact': email.contact.name if email.contact else None,
            })

        return Response(results)


class EmailTemplateViewSet(BaseModelViewSet):
    """ViewSet for EmailTemplate management with preview and duplication"""
    queryset = EmailTemplate.objects.all()
    serializer_class = EmailTemplateSerializer
    permission_classes = [IsAuthenticated, PersonForConfigurationWrites]
    search_fields = ['name', 'template_type', 'subject', 'body_text']
    ordering_fields = ['created_at', 'name', 'template_type', 'language']
    ordering = ['-created_at', 'name']
    filterset_fields = ['template_type', 'language', 'is_active', 'department']

    def get_queryset(self):
        """Override queryset to support has_campaigns filter"""
        queryset = super().get_queryset()

        # Filter by has_campaigns parameter
        has_campaigns = self.request.query_params.get('has_campaigns')
        if has_campaigns is not None:
            if has_campaigns.lower() in ['true', '1', 'yes']:
                # Only templates used in campaigns
                queryset = queryset.annotate(
                    campaign_count=Count('campaigns')
                ).filter(campaign_count__gt=0)
            elif has_campaigns.lower() in ['false', '0', 'no']:
                # Only templates NOT used in campaigns
                queryset = queryset.annotate(
                    campaign_count=Count('campaigns')
                ).filter(campaign_count=0)

        return queryset

    # The Email Templates page selects templates and activates, deactivates or deletes them.
    bulk_allowed = frozenset({'activate', 'deactivate', 'delete'})
    bulk_noun = 'template'

    @action(detail=True, methods=['get'])
    def preview(self, request, pk=None):
        """
        GET /api/v1/email-templates/{id}/preview/
        Renders template with sample data
        """
        template = self.get_object()

        # Sample context data for preview
        sample_context = {
            # Common variables
            'company_name': 'Acme Corp',
            'contact_name': 'John Doe',
            'current_year': '2025',
            'unsubscribe_url': 'https://example.com/unsubscribe',

            # Renewal variables
            'contract_number': 'C-2025-001',
            'end_date': '2025-12-31',
            'days_until_expiry': '30',
            'monthly_value': '$500',

            # Invoice variables
            'invoice_number': 'INV-2025-001',
            'due_date': '2025-02-15',
            'total_amount': '$1,500',
            'payment_url': 'https://example.com/pay/inv-001',
            'days_overdue': '7',

            # Zone variables
            'zone_name': 'Main Restaurant',
            'offline_duration': '48 hours',
            'support_email': 'support@bmasiamusic.com',

            # Other variables
            'login_url': 'https://example.com/login',
            'start_date': '2025-01-01',
        }

        # Render template
        rendered = template.render(sample_context)

        return Response({
            'subject': rendered['subject'],
            'body_text': rendered['body_text'],
            'body_html': rendered['body_html'],
            'sample_context': sample_context
        })

    @action(detail=False, methods=['get'])
    def variables(self, request):
        """
        GET /api/v1/email-templates/variables/?template_type=renewal_30_days
        Returns list of available variables for a template type
        """
        template_type = request.query_params.get('template_type')

        if not template_type:
            return Response(
                {'error': 'template_type query parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Common variables available to all templates
        common_vars = [
            {'name': 'company_name', 'description': 'Company name', 'example': 'Acme Corp'},
            {'name': 'contact_name', 'description': 'Contact person name', 'example': 'John Doe'},
            {'name': 'current_year', 'description': 'Current year', 'example': '2025'},
            {'name': 'unsubscribe_url', 'description': 'Unsubscribe link', 'example': 'https://example.com/unsubscribe'},
        ]

        # Template-type specific variables
        type_vars_map = {
            # Renewal templates
            'renewal_30_days': [
                {'name': 'contract_number', 'description': 'Contract number', 'example': 'C-2025-001'},
                {'name': 'end_date', 'description': 'Contract end date', 'example': '2025-12-31'},
                {'name': 'days_until_expiry', 'description': 'Days until contract expires', 'example': '30'},
                {'name': 'monthly_value', 'description': 'Monthly contract value', 'example': '$500'},
            ],
            'renewal_14_days': [
                {'name': 'contract_number', 'description': 'Contract number', 'example': 'C-2025-001'},
                {'name': 'end_date', 'description': 'Contract end date', 'example': '2025-12-31'},
                {'name': 'days_until_expiry', 'description': 'Days until contract expires', 'example': '14'},
                {'name': 'monthly_value', 'description': 'Monthly contract value', 'example': '$500'},
            ],
            'renewal_7_days': [
                {'name': 'contract_number', 'description': 'Contract number', 'example': 'C-2025-001'},
                {'name': 'end_date', 'description': 'Contract end date', 'example': '2025-12-31'},
                {'name': 'days_until_expiry', 'description': 'Days until contract expires', 'example': '7'},
                {'name': 'monthly_value', 'description': 'Monthly contract value', 'example': '$500'},
            ],
            'renewal_urgent': [
                {'name': 'contract_number', 'description': 'Contract number', 'example': 'C-2025-001'},
                {'name': 'end_date', 'description': 'Contract end date', 'example': '2025-12-31'},
                {'name': 'days_until_expiry', 'description': 'Days until contract expires', 'example': '3'},
                {'name': 'monthly_value', 'description': 'Monthly contract value', 'example': '$500'},
            ],
            # Invoice templates
            'invoice_new': [
                {'name': 'invoice_number', 'description': 'Invoice number', 'example': 'INV-2025-001'},
                {'name': 'due_date', 'description': 'Payment due date', 'example': '2025-02-15'},
                {'name': 'total_amount', 'description': 'Total invoice amount', 'example': '$1,500'},
                {'name': 'payment_url', 'description': 'Payment link', 'example': 'https://example.com/pay'},
            ],
            'payment_reminder_7_days': [
                {'name': 'invoice_number', 'description': 'Invoice number', 'example': 'INV-2025-001'},
                {'name': 'due_date', 'description': 'Payment due date', 'example': '2025-02-15'},
                {'name': 'total_amount', 'description': 'Total invoice amount', 'example': '$1,500'},
                {'name': 'payment_url', 'description': 'Payment link', 'example': 'https://example.com/pay'},
                {'name': 'days_overdue', 'description': 'Days payment is overdue', 'example': '7'},
            ],
            'payment_reminder_14_days': [
                {'name': 'invoice_number', 'description': 'Invoice number', 'example': 'INV-2025-001'},
                {'name': 'due_date', 'description': 'Payment due date', 'example': '2025-02-15'},
                {'name': 'total_amount', 'description': 'Total invoice amount', 'example': '$1,500'},
                {'name': 'payment_url', 'description': 'Payment link', 'example': 'https://example.com/pay'},
                {'name': 'days_overdue', 'description': 'Days payment is overdue', 'example': '14'},
            ],
            'payment_overdue': [
                {'name': 'invoice_number', 'description': 'Invoice number', 'example': 'INV-2025-001'},
                {'name': 'due_date', 'description': 'Payment due date', 'example': '2025-02-15'},
                {'name': 'total_amount', 'description': 'Total invoice amount', 'example': '$1,500'},
                {'name': 'payment_url', 'description': 'Payment link', 'example': 'https://example.com/pay'},
                {'name': 'days_overdue', 'description': 'Days payment is overdue', 'example': '30'},
            ],
            # Zone offline templates
            'zone_offline_48h': [
                {'name': 'zone_name', 'description': 'Zone name', 'example': 'Main Restaurant'},
                {'name': 'offline_duration', 'description': 'How long zone has been offline', 'example': '48 hours'},
                {'name': 'support_email', 'description': 'Support contact email', 'example': 'support@bmasiamusic.com'},
            ],
            'zone_offline_7d': [
                {'name': 'zone_name', 'description': 'Zone name', 'example': 'Main Restaurant'},
                {'name': 'offline_duration', 'description': 'How long zone has been offline', 'example': '7 days'},
                {'name': 'support_email', 'description': 'Support contact email', 'example': 'support@bmasiamusic.com'},
            ],
            # General templates
            'welcome': [
                {'name': 'login_url', 'description': 'Login URL', 'example': 'https://example.com/login'},
            ],
            'contract_signed': [
                {'name': 'contract_number', 'description': 'Contract number', 'example': 'C-2025-001'},
                {'name': 'start_date', 'description': 'Contract start date', 'example': '2025-01-01'},
            ],
        }

        # Get template-specific variables
        type_vars = type_vars_map.get(template_type, [])

        return Response({
            'template_type': template_type,
            'variables': common_vars + type_vars
        })

    @action(detail=True, methods=['post'])
    def duplicate(self, request, pk=None):
        """
        POST /api/v1/email-templates/{id}/duplicate/
        Returns template data for duplication (frontend creates new template with different type)
        Note: Since template_type is unique, actual duplication must be done via POST /api/v1/email-templates/
        """
        original = self.get_object()

        # Return template data that can be used to create a new template
        # The frontend should create a new template with a different template_type
        return Response({
            'message': 'Use this data to create a new template with a different template type',
            'template_data': {
                'name': f"{original.name} (Copy)",
                'subject': original.subject,
                'body_text': original.body_text,
                'body_html': original.body_html,
                'language': original.language,
                'department': original.department,
                'is_active': False,
                'notes': f"Duplicated from {original.name}",
            }
        })


class EmailSequenceViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for EmailSequence model.
    Provides CRUD operations for email sequences.
    """
    queryset = EmailSequence.objects.all().prefetch_related('steps')
    serializer_class = EmailSequenceSerializer
    permission_classes = [IsAuthenticated, PersonForConfigurationWrites]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['status']
    search_fields = ['name', 'description']
    ordering_fields = ['created_at', 'name']
    ordering = ['-created_at']

    def perform_create(self, serializer):
        """Auto-set created_by to current user"""
        serializer.save(created_by=self.request.user)


class SequenceStepViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for SequenceStep model.
    Provides CRUD operations for sequence steps.
    """
    queryset = SequenceStep.objects.all().select_related('sequence', 'email_template')
    serializer_class = SequenceStepSerializer
    permission_classes = [IsAuthenticated, PersonForConfigurationWrites]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['sequence', 'is_active']
    search_fields = ['name']
    ordering_fields = ['step_number', 'created_at']
    ordering = ['sequence', 'step_number']


class SequenceEnrollmentViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for SequenceEnrollment model.
    Provides CRUD operations plus custom actions for enrollment management.
    """
    queryset = SequenceEnrollment.objects.all().select_related(
        'sequence', 'contact', 'company'
    ).prefetch_related('step_executions')
    serializer_class = SequenceEnrollmentSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['status', 'sequence', 'contact']
    search_fields = ['contact__email', 'contact__first_name', 'contact__last_name', 'company__name']
    ordering_fields = ['enrolled_at', 'started_at']
    ordering = ['-enrolled_at']

    @action(detail=False, methods=['post'])
    def enroll(self, request):
        """
        Enroll a contact in a sequence.

        Request body:
        {
            "sequence_id": "uuid",
            "contact_id": "uuid",
            "company_id": "uuid" (optional),
            "notes": "string" (optional)
        }
        """
        from crm_app.services.email_service import EmailService

        sequence_id = request.data.get('sequence_id')
        contact_id = request.data.get('contact_id')
        company_id = request.data.get('company_id')
        notes = request.data.get('notes', '')

        if not sequence_id or not contact_id:
            return Response(
                {'error': 'sequence_id and contact_id are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            email_service = EmailService()
            enrollment = email_service.enroll_contact_in_sequence(
                sequence_id=sequence_id,
                contact_id=contact_id,
                company_id=company_id,
                notes=notes
            )

            serializer = self.get_serializer(enrollment)
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        except ValueError as e:  # the service's own messages (unknown sequence, unsubscribed, ...)
            return Response(
                {'error': str(e)},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {'error': internal_error_text(request, e, 'Failed to enroll contact')},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['post'])
    def unenroll(self, request, pk=None):
        """
        Unenroll a contact from a sequence.

        Request body:
        {
            "reason": "manual" (optional)
        }
        """
        from crm_app.services.email_service import EmailService

        enrollment = self.get_object()
        reason = request.data.get('reason', 'manual')

        try:
            email_service = EmailService()
            success = email_service.unenroll_contact(
                enrollment_id=enrollment.id,
                reason=reason
            )

            if success:
                # Refresh from database
                enrollment.refresh_from_db()
                serializer = self.get_serializer(enrollment)
                return Response(serializer.data)
            else:
                return Response(
                    {'error': 'Failed to unenroll contact'},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )

        except Exception as e:
            return Response(
                {'error': internal_error_text(request, e, 'Failed to unenroll contact')},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def perform_create(self, serializer):
        """Schedule first step when enrollment is created via direct POST"""
        from crm_app.services.email_service import email_service

        enrollment = serializer.save()

        # Schedule the first step for this enrollment
        email_service.schedule_step_execution(enrollment, step_number=1)

    def update(self, request, *args, **kwargs):
        """After a resume, ``resume_note`` says what a person has to do before the next email goes out, if anything."""
        self.resume_note = ''
        response = super().update(request, *args, **kwargs)
        if self.resume_note:
            response.data['resume_note'] = self.resume_note
        return response

    @transaction.atomic
    def perform_update(self, serializer):
        """Change the enrolment as it is now, not as it was read. Resuming brings back the step that was due"""
        from crm_app.services.sequence_steps import resume_steps

        enrollment = SequenceEnrollment.objects.select_for_update().get(pk=serializer.instance.pk)
        resumed = enrollment.status != 'active' and serializer.validated_data.get('status') == 'active'
        serializer.instance = enrollment
        serializer.save()
        if resumed:
            self.resume_note = resume_steps(enrollment)
            enrollment.refresh_from_db()

    @staticmethod
    def _enrollment_not_active(enrollment):
        return Response({
            'success': False, 'code': 'enrollment_not_active',
            'error': f'This enrolment is {enrollment.get_status_display().lower()}. Nothing was sent.',
        }, status=status.HTTP_409_CONFLICT)

    @action(detail=True, methods=['post'])
    def trigger_send(self, request, pk=None):
        """
        Immediately trigger the next pending step for this enrollment.
        Useful for testing email sender routing.

        A step planned for later is not sent at once: the answer is 409
        ``before_planned_date`` with the step and its date, and the request is repeated
        with ``{"send_early": "<execution_id>"}``. The yes names one step, so repeating it
        never sends the next one.
        """
        from crm_app.services.email_service import email_service

        enrollment = self.get_object()
        if enrollment.status != 'active':
            return self._enrollment_not_active(enrollment)

        # The last step may have been sent without the next one being scheduled
        email_service.schedule_missing_step(enrollment.id)

        # Get or create pending step execution
        pending_execution = enrollment.step_executions.filter(
            status__in=['scheduled', 'pending']
        ).order_by('step__step_number').first()

        if not pending_execution:
            # Try to schedule the first step if none exists
            execution = email_service.schedule_step_execution(
                enrollment, step_number=enrollment.current_step_number or 1
            )
            if not execution:
                return Response(
                    {'error': 'No pending steps to execute'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            pending_execution = execution

        if (pending_execution.status == 'scheduled' and pending_execution.scheduled_for > timezone.now()
                and request.data.get('send_early') != str(pending_execution.id)):
            planned = timezone.localtime(pending_execution.scheduled_for)
            step = pending_execution.step
            return Response({
                'success': False, 'code': 'before_planned_date', 'execution_id': str(pending_execution.id),
                'step_number': step.step_number, 'step_name': step.name,
                'scheduled_for': planned.isoformat(),
                'error': f'Step {step.step_number} is planned for {planned:%d %b %Y, %H:%M}. Nothing was sent. '
                         f'Send it now anyway?',
            }, status=status.HTTP_409_CONFLICT)

        # Execute the step immediately
        try:
            success = email_service.execute_sequence_step(pending_execution.id)

            if success:
                pending_execution.refresh_from_db()
                return Response({
                    'success': True,
                    'message': 'Email sent successfully',
                    'execution_id': str(pending_execution.id),
                    'from_email': pending_execution.email_log.from_email if pending_execution.email_log else None
                })
            else:
                pending_execution.refresh_from_db()
                if pending_execution.status == 'skipped':
                    return Response({'success': False, 'code': 'contact_unavailable',
                                     'error': pending_execution.error_message}, status=status.HTTP_409_CONFLICT)
                from crm_app.services.sequence_steps import MAY_HAVE_BEEN_SENT
                if pending_execution.error_message == MAY_HAVE_BEEN_SENT:
                    return Response({'success': False, 'code': 'may_have_been_sent',
                                     'error': MAY_HAVE_BEEN_SENT}, status=status.HTTP_409_CONFLICT)
                if pending_execution.status in ('sent', 'pending'):
                    return Response({
                        'success': False, 'code': 'already_handled',
                        'error': 'This step was already sent.' if pending_execution.status == 'sent' else
                                 'This step is being sent, or its sending was interrupted. An Admin can release an '
                                 'interrupted step after checking the email log.',
                    }, status=status.HTTP_409_CONFLICT)
                enrollment.refresh_from_db()
                if pending_execution.status == 'scheduled' and enrollment.status != 'active':
                    return self._enrollment_not_active(enrollment)
                return Response({
                    'success': False,
                    'error': mail_failure_text(request, 'Failed to send the sequence email',
                                               pending_execution.error_message or 'unknown error'),
                }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        except Exception as e:
            return Response(
                {'error': internal_error_text(request, e, 'Failed to send email')},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


class SequenceStepExecutionViewSet(viewsets.ReadOnlyModelViewSet):
    """
    ViewSet for SequenceStepExecution model.
    Read-only ViewSet for viewing execution logs. The one change is ``release``.
    """
    queryset = SequenceStepExecution.objects.all().select_related(
        'enrollment__contact',
        'enrollment__sequence',
        'step',
        'email_log'
    )
    serializer_class = SequenceStepExecutionSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['status', 'enrollment', 'step']
    search_fields = ['enrollment__contact__email', 'step__name']
    ordering_fields = ['scheduled_for', 'sent_at', 'step__step_number']
    ordering = ['-scheduled_for']

    @action(detail=False, methods=['get'])
    def overdue(self, request):
        """
        GET /api/v1/sequence-executions/overdue/
        Steps planned more than a week ago. The job does not send them; a person does ("send now") or pauses.
        """
        from crm_app.services.sequence_steps import overdue_steps

        steps = overdue_steps(self.filter_queryset(self.get_queryset()))
        return Response([{
            'id': str(execution.pk),
            'enrollment': str(execution.enrollment_id),
            'sequence_name': execution.enrollment.sequence.name,
            'step_name': execution.step.name,
            'contact_name': execution.enrollment.contact.name,
            'scheduled_for': execution.scheduled_for,
        } for execution in steps])

    @action(detail=False, methods=['get'])
    def interrupted(self, request):
        """
        GET /api/v1/sequence-executions/interrupted/
        Steps whose sending started and never finished, with what the email log says.
        """
        from crm_app.services.sequence_steps import email_logs_of, interrupted_steps

        steps = interrupted_steps(self.filter_queryset(self.get_queryset()))
        return Response([{
            'id': str(execution.pk),
            'sequence_name': execution.enrollment.sequence.name,
            'step_name': execution.step.name,
            'contact_name': execution.enrollment.contact.name,
            'interrupted_at': execution.updated_at,
            'note': execution.error_message,
            'email_logs': list(email_logs_of(execution).values('id', 'status', 'subject', 'created_at', 'sent_at')),
        } for execution in steps])

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated, AdminOnWebsite])
    def release(self, request, pk=None):
        """
        POST /api/v1/sequence-executions/{id}/release/  {"email_left": true | false}
        An Admin settles an interrupted step after checking the email log: true counts it as
        sent and schedules the next step, false puts it back to be sent. Sends nothing itself.
        """
        from crm_app.services.sequence_steps import ReleaseRefused, release_step

        email_left = request.data.get('email_left')
        if not isinstance(email_left, bool):
            return Response({'error': 'Say whether the email left: "email_left" is true or false.'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            execution = release_step(self.get_object().pk, email_left, request.user)
        except ReleaseRefused as refused:
            return Response({'code': refused.code, 'error': str(refused)}, status=status.HTTP_409_CONFLICT)
        return Response(self.get_serializer(execution).data)


class CustomerSegmentViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for CustomerSegment model.
    Provides CRUD operations plus custom actions for segment management.
    """
    queryset = CustomerSegment.objects.all().select_related('created_by')
    serializer_class = CustomerSegmentSerializer
    permission_classes = [IsAuthenticated, PersonForConfigurationWrites]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['status', 'segment_type', 'created_by']
    search_fields = ['name', 'description', 'tags']
    ordering_fields = ['created_at', 'name', 'member_count', 'last_used_at']
    ordering = ['-created_at']

    def get_queryset(self):
        """Filter based on user role"""
        queryset = super().get_queryset()
        user = self.request.user

        # Non-admins only see their own segments + active public segments
        if user.role != 'Admin':
            queryset = queryset.filter(
                Q(created_by=user) | Q(status='active')
            )

        return queryset

    @action(detail=True, methods=['get'])
    def members(self, request, pk=None):
        """
        Get all members of this segment.

        Query params:
        - limit: Max number of results (default: 100)
        - offset: Pagination offset
        """
        segment = self.get_object()
        limit = int(request.query_params.get('limit', 100))
        offset = int(request.query_params.get('offset', 0))

        try:
            members = segment.get_members()
            total_count = members.count()

            # Paginate
            members_page = members[offset:offset+limit]

            # Serialize
            serializer = ContactSerializer(members_page, many=True, context={'request': request})

            return Response({
                'count': total_count,
                'results': serializer.data,
                'segment_name': segment.name,
                'segment_type': segment.segment_type,
            })
        except Exception as e:
            return error_response(request, e)

    @action(detail=True, methods=['post'])
    def recalculate(self, request, pk=None):
        """
        Manually recalculate segment member count.
        Useful after bulk data changes.
        """
        segment = self.get_object()

        try:
            new_count = segment.update_member_count()

            return Response({
                'message': 'Segment recalculated successfully',
                'member_count': new_count,
                'last_calculated_at': segment.last_calculated_at,
            })
        except Exception as e:
            return error_response(request, e)

    @action(detail=True, methods=['post'])
    def enroll_in_sequence(self, request, pk=None):
        """
        Enroll all segment members in an email sequence.

        Request body:
        {
            "sequence_id": "uuid",
            "notes": "string" (optional)
        }
        """
        from crm_app.services.email_service import EmailService

        segment = self.get_object()
        sequence_id = request.data.get('sequence_id')
        notes = request.data.get('notes', f'Enrolled via segment: {segment.name}')

        if not sequence_id:
            return Response(
                {'error': 'sequence_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Verify sequence exists
        try:
            sequence = EmailSequence.objects.get(id=sequence_id)
        except EmailSequence.DoesNotExist:
            return Response(
                {'error': 'Email sequence not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Get all segment members
        try:
            members = segment.get_members()
        except Exception as e:
            return error_response(request, e, 'Error getting segment members')

        email_service = EmailService()
        enrolled_count = 0
        skipped_count = 0
        errors = []

        for contact in members:
            try:
                # Check if already enrolled
                existing = SequenceEnrollment.objects.filter(
                    sequence=sequence,
                    contact=contact
                ).exists()

                if existing:
                    skipped_count += 1
                    continue

                # Enroll contact
                email_service.enroll_in_sequence(
                    company=contact.company,
                    contact=contact,
                    sequence=sequence,
                    enrolled_by=request.user
                )
                enrolled_count += 1

            except Exception as e:
                errors.append(f"{contact.email}: {internal_error_text(request, e, 'could not be enrolled')}")
                skipped_count += 1

        # Mark segment as used
        try:
            segment.mark_as_used()
        except Exception:
            pass  # Don't fail if tracking fails

        return Response({
            'message': f'Enrolled {enrolled_count} contacts in sequence',
            'enrolled_count': enrolled_count,
            'skipped_count': skipped_count,
            'total_members': members.count(),
            'errors': errors[:10],  # Limit error list
            'sequence_name': sequence.name,
            'segment_name': segment.name,
        }, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'])
    def duplicate(self, request, pk=None):
        """
        Duplicate this segment with a new name.

        Request body:
        {
            "name": "New Segment Name"
        }
        """
        segment = self.get_object()
        new_name = request.data.get('name')

        if not new_name:
            return Response(
                {'error': 'name is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check name uniqueness
        if CustomerSegment.objects.filter(name=new_name).exists():
            return Response(
                {'error': 'Segment with this name already exists'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Clone segment
        new_segment = CustomerSegment.objects.create(
            name=new_name,
            description=f'Cloned from: {segment.name}',
            segment_type=segment.segment_type,
            status='active',
            filter_criteria=segment.filter_criteria.copy() if segment.filter_criteria else {},
            created_by=request.user,
            tags=segment.tags,
        )

        # Copy static members if static segment
        if segment.segment_type == 'static':
            new_segment.static_contacts.set(segment.static_contacts.all())
            new_segment.static_companies.set(segment.static_companies.all())

        # Calculate member count
        try:
            new_segment.update_member_count()
        except Exception:
            pass  # Don't fail if calculation fails

        serializer = self.get_serializer(new_segment)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'])
    def validate_filters(self, request):
        """
        Validate filter criteria and return estimated member count.
        Used for preview before saving.

        Request body:
        {
            "filter_criteria": {...}
        }
        """
        filter_criteria = request.data.get('filter_criteria')

        if not filter_criteria:
            return Response(
                {'error': 'filter_criteria is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Create temporary segment (don't save)
        temp_segment = CustomerSegment(
            name='temp',
            segment_type='dynamic',
            filter_criteria=filter_criteria
        )

        try:
            members = temp_segment.get_members()
            count = members.count()
            preview = members[:5]

            return Response({
                'valid': True,
                'estimated_count': count,
                'preview': ContactSerializer(preview, many=True, context={'request': request}).data
            })
        except Exception as e:
            reason = client_error_text(e)  # a bad field or value in the criteria: say which
            if reason:
                return Response({'valid': False, 'error': reason}, status=status.HTTP_400_BAD_REQUEST)
            return Response({
                'valid': False,
                'error': internal_error_text(request, e, 'These filter criteria could not be applied'),
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# Support Ticket System ViewSets
# These limit agents only, never people.
from case_routing.permissions import AgentKeepsToItsCases, AgentLinksOnlyItsCases, only_readable  # noqa: E402
from case_routing.serializers import TICKET_PREFETCH, TICKET_SELECT  # noqa: E402


class TicketViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing support tickets with filtering, search, and custom actions.
    Provides comprehensive ticket management including assignment, comments, and statistics.
    """
    queryset = Ticket.objects.all()
    serializer_class = TicketSerializer
    permission_classes = [IsAuthenticated, AgentKeepsToItsCases]
    filterset_fields = ['status', 'priority', 'category', 'company', 'assigned_to', 'zone']
    search_fields = ['ticket_number', 'subject', 'description', 'company__name']
    ordering_fields = ['created_at', 'priority', 'status', 'due_date']
    ordering = ['-created_at']

    def get_queryset(self):
        """Apply custom filters and optimize queries"""
        queryset = super().get_queryset()

        # Custom filters from query parameters
        assigned_team = self.request.query_params.get('assigned_team', None)
        my_tickets = self.request.query_params.get('my_tickets', None)
        unassigned = self.request.query_params.get('unassigned', None)
        open_tickets = self.request.query_params.get('open', None)

        # Filter by team
        if assigned_team:
            queryset = queryset.filter(assigned_team=assigned_team)

        # Filter by current user's assigned tickets
        if my_tickets == 'true' and self.request.user.is_authenticated:
            queryset = queryset.filter(assigned_to=self.request.user)

        # Filter unassigned tickets
        if unassigned == 'true':
            queryset = queryset.filter(assigned_to__isnull=True)

        # Filter open tickets (exclude resolved and closed)
        if open_tickets == 'true':
            queryset = queryset.exclude(status__in=['resolved', 'closed'])

        # Optimize with select_related and prefetch_related
        queryset = queryset.select_related(
            'company', 'contact', 'zone', 'assigned_to', 'created_by', *TICKET_SELECT
        ).prefetch_related('comments', 'attachments', *TICKET_PREFETCH)
        if self.action == 'list':
            # Comment authors, uploaders and comment counts once per page (no per-row queries).
            from crm_app.services.list_querysets import ticket_list_queryset
            queryset = ticket_list_queryset(queryset)

        return queryset

    @action(detail=True, methods=['post'])
    def add_comment(self, request, pk=None):
        """
        Add a comment to a ticket.

        Request body:
        {
            "text": "Comment text here",
            "is_internal": false
        }
        """
        ticket = self.get_object()
        text = request.data.get('text')
        is_internal = request.data.get('is_internal', False)

        if not text:
            return Response(
                {'error': 'text is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            # Create the comment
            comment = TicketComment.objects.create(
                ticket=ticket,
                author=request.user,
                text=text,
                is_internal=is_internal
            )

            # Return updated ticket with new comment
            serializer = self.get_serializer(ticket)
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        except Exception as e:
            return error_response(request, e)

    @action(detail=True, methods=['post'])
    def assign(self, request, pk=None):
        """
        Assign or unassign a ticket to a user. A new ticket becomes 'assigned', an 'assigned' one
        without a person becomes 'new' again; any later status (in progress to closed) is kept.

        Request body:
        {
            "user_id": "uuid-string"  // or null to unassign
        }
        """
        ticket = self.get_object()
        user_id = request.data.get('user_id')

        try:
            if user_id:
                # Assign to user
                user = User.objects.get(pk=user_id)
                ticket.assigned_to = user
                ticket.assigned_team = user.role
                if ticket.status == 'new':
                    ticket.status = 'assigned'
            else:
                # Unassign ticket
                ticket.assigned_to = None
                ticket.assigned_team = ''
                if ticket.status == 'assigned':
                    ticket.status = 'new'

            ticket.save()

            # Return updated ticket
            serializer = self.get_serializer(ticket)
            return Response(serializer.data)

        except User.DoesNotExist:
            return Response(
                {'error': 'User not found'},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return error_response(request, e)

    @action(detail=False, methods=['get'])
    def stats(self, request):
        """
        Get ticket statistics including counts by status, priority, and user.

        Returns:
        {
            "total": 150,
            "by_status": {"new": 20, "assigned": 30, ...},
            "by_priority": {"low": 10, "medium": 50, ...},
            "my_open_tickets": 5,
            "unassigned": 10,
            "overdue": 3
        }
        """
        queryset = self.get_queryset()

        # Total tickets
        total = queryset.count()

        # Count by status
        by_status = {}
        for status_choice in Ticket.STATUS_CHOICES:
            status_key = status_choice[0]
            by_status[status_key] = queryset.filter(status=status_key).count()

        # Count by priority
        by_priority = {}
        for priority_choice in Ticket.PRIORITY_CHOICES:
            priority_key = priority_choice[0]
            by_priority[priority_key] = queryset.filter(priority=priority_key).count()

        # My open tickets
        my_open_tickets = 0
        if request.user.is_authenticated:
            my_open_tickets = queryset.filter(
                assigned_to=request.user
            ).exclude(status__in=['resolved', 'closed']).count()

        # Unassigned tickets
        unassigned = queryset.filter(assigned_to__isnull=True).count()

        # Overdue tickets (using property, so need to iterate)
        overdue_count = 0
        for ticket in queryset.exclude(status__in=['resolved', 'closed']):
            if ticket.is_overdue:
                overdue_count += 1

        return Response({
            'total': total,
            'by_status': by_status,
            'by_priority': by_priority,
            'my_open_tickets': my_open_tickets,
            'unassigned': unassigned,
            'overdue': overdue_count
        })


class TicketCommentViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing ticket comments.
    Supports filtering by ticket and auto-sets author from request user.
    """
    queryset = TicketComment.objects.all()
    serializer_class = TicketCommentSerializer
    permission_classes = [IsAuthenticated, AgentKeepsToItsCases]

    def get_queryset(self):
        """Filter by ticket if provided"""
        queryset = super().get_queryset()

        # Filter by ticket if provided in query params
        ticket_id = self.request.query_params.get('ticket', None)
        if ticket_id:
            queryset = queryset.filter(ticket_id=ticket_id)

        # Optimize with select_related
        queryset = queryset.select_related('author', 'ticket')

        return only_readable(queryset, self.request)


class TicketAttachmentViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing ticket file attachments.
    Supports file uploads with metadata tracking.
    """
    queryset = TicketAttachment.objects.all()
    serializer_class = TicketAttachmentSerializer
    permission_classes = [IsAuthenticated, AgentKeepsToItsCases]
    parser_classes = [MultiPartParser, FormParser]

    def get_queryset(self):
        return only_readable(super().get_queryset(), self.request)

    def create(self, request, *args, **kwargs):
        """Handle file upload with metadata"""
        try:
            # Get file from request
            file = request.FILES.get('file')
            if not file:
                return Response(
                    {'error': 'file is required'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get ticket_id from request data
            ticket_id = request.data.get('ticket')
            if not ticket_id:
                return Response(
                    {'error': 'ticket is required'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Verify ticket exists
            try:
                ticket = Ticket.objects.get(pk=ticket_id)
            except Ticket.DoesNotExist:
                return Response(
                    {'error': 'Ticket not found'},
                    status=status.HTTP_404_NOT_FOUND
                )

            # Create attachment
            attachment = TicketAttachment.objects.create(
                ticket=ticket,
                file=file,
                name=file.name,
                size=file.size,
                uploaded_by=request.user
            )

            # Serialize and return
            serializer = self.get_serializer(attachment)
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        except Exception as e:
            return error_response(request, e)


# ============================================================================
# Knowledge Base System ViewSets
# ============================================================================

class KBCategoryViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing KB categories with hierarchical support.
    Supports parent/child relationships and active/inactive filtering.
    """
    queryset = KBCategory.objects.all().prefetch_related('parent', 'children')
    serializer_class = KBCategorySerializer
    permission_classes = [IsAuthenticated, PersonForConfigurationWrites]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['is_active', 'parent']
    search_fields = ['name', 'description']
    ordering_fields = ['name', 'display_order']
    ordering = ['display_order', 'name']


class KBTagViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing KB tags.
    Simple CRUD operations for article tagging.
    """
    queryset = KBTag.objects.all().order_by('name')
    serializer_class = KBTagSerializer
    permission_classes = [IsAuthenticated, PersonForConfigurationWrites]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name']
    ordering = ['name']


class KBArticleViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing KB articles with full-text search and analytics.
    Supports custom actions for view tracking, ratings, and related articles.
    """
    queryset = KBArticle.objects.all()
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['status', 'visibility', 'category', 'featured', 'tags']
    search_fields = ['article_number', 'title', 'content', 'excerpt']
    ordering_fields = ['created_at', 'updated_at', 'published_at', 'view_count', 'helpful_count']
    ordering = ['-published_at', '-created_at']

    def get_queryset(self):
        """Optimize queryset with select_related and prefetch_related"""
        queryset = super().get_queryset()
        queryset = queryset.select_related('category', 'author').prefetch_related(
            'tags',
            'attachments',
            'outgoing_relations__to_article'
        )
        return queryset

    def get_serializer_class(self):
        """Use lightweight serializer for list views"""
        if self.action == 'list':
            return KBArticleListSerializer
        return KBArticleSerializer

    @action(detail=True, methods=['post'])
    def record_view(self, request, pk=None):
        """
        Record article view for analytics.
        POST /api/v1/kb/articles/{id}/record_view/
        Body: { "session_id": "unique-session-id" }
        """
        article = self.get_object()
        session_id = request.data.get('session_id')

        if not session_id:
            return Response(
                {'error': 'session_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get IP address
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip_address = x_forwarded_for.split(',')[0]
        else:
            ip_address = request.META.get('REMOTE_ADDR')

        # Create view record (unique constraint prevents duplicates)
        try:
            view_record = KBArticleView.objects.create(
                article=article,
                user=request.user if request.user.is_authenticated else None,
                ip_address=ip_address,
                session_id=session_id
            )

            # Increment view count
            article.view_count += 1
            article.save(update_fields=['view_count'])

            return Response({
                'message': 'View recorded',
                'view_count': article.view_count
            }, status=status.HTTP_201_CREATED)

        except Exception as e:
            # View already exists for this session
            return Response({
                'message': 'View already recorded for this session',
                'view_count': article.view_count
            }, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'])
    def rate(self, request, pk=None):
        """
        Rate article as helpful or not helpful.
        POST /api/v1/kb/articles/{id}/rate/
        Body: { "is_helpful": true/false }
        """
        article = self.get_object()
        is_helpful = request.data.get('is_helpful')

        if is_helpful is None:
            return Response(
                {'error': 'is_helpful field is required (true or false)'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Create or update rating
        rating, created = KBArticleRating.objects.update_or_create(
            article=article,
            user=request.user,
            defaults={'is_helpful': is_helpful}
        )

        # Recalculate counts
        article.helpful_count = article.ratings.filter(is_helpful=True).count()
        article.not_helpful_count = article.ratings.filter(is_helpful=False).count()
        article.save(update_fields=['helpful_count', 'not_helpful_count'])

        return Response({
            'message': 'Rating saved' if created else 'Rating updated',
            'helpful_count': article.helpful_count,
            'not_helpful_count': article.not_helpful_count,
            'helpfulness_ratio': article.get_helpfulness_ratio()
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @action(detail=True, methods=['get'])
    def related(self, request, pk=None):
        """
        Get related articles.
        GET /api/v1/kb/articles/{id}/related/
        """
        article = self.get_object()
        relations = article.outgoing_relations.select_related('to_article').all()

        related_articles = []
        for relation in relations:
            related_articles.append({
                'id': relation.to_article.id,
                'article_number': relation.to_article.article_number,
                'title': relation.to_article.title,
                'slug': relation.to_article.slug,
                'relation_type': relation.relation_type,
                'relation_type_display': relation.get_relation_type_display()
            })

        return Response(related_articles)

    @action(detail=True, methods=['post'], parser_classes=[MultiPartParser, FormParser])
    def add_attachment(self, request, pk=None):
        """
        Upload file attachment to article.
        POST /api/v1/kb/articles/{id}/add_attachment/
        Body: multipart/form-data with 'file' field
        """
        article = self.get_object()
        file = request.FILES.get('file')

        if not file:
            return Response(
                {'error': 'file is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Create attachment
        attachment = KBArticleAttachment.objects.create(
            article=article,
            file=file,
            filename=file.name,
            file_size=file.size,
            uploaded_by=request.user
        )

        serializer = KBArticleAttachmentSerializer(attachment)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated, AgentLinksOnlyItsCases])
    def link_to_ticket(self, request, pk=None):
        """
        Link article to a support ticket.
        POST /api/v1/kb/articles/{id}/link_to_ticket/
        Body: { "ticket_id": "uuid", "is_helpful": true/false (optional) }
        """
        article = self.get_object()
        ticket_id = request.data.get('ticket_id')
        is_helpful = request.data.get('is_helpful')

        if not ticket_id:
            return Response(
                {'error': 'ticket_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Verify ticket exists
        try:
            ticket = Ticket.objects.get(pk=ticket_id)
        except Ticket.DoesNotExist:
            return Response(
                {'error': 'Ticket not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Create or update link
        link, created = TicketKBArticle.objects.update_or_create(
            ticket=ticket,
            article=article,
            defaults={
                'linked_by': request.user,
                'is_helpful': is_helpful
            }
        )

        serializer = TicketKBArticleSerializer(link)
        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK
        )

    @action(detail=False, methods=['get'])
    def search(self, request):
        """
        Full-text search using PostgreSQL search_vector.
        GET /api/v1/kb/articles/search/?q=query
        Falls back to simple filtering on SQLite.
        """
        query = request.query_params.get('q', '').strip()

        if not query:
            return Response(
                {'error': 'q parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check database vendor
        from django.db import connection

        if connection.vendor == 'postgresql':
            # Use full-text search on PostgreSQL
            from django.contrib.postgres.search import SearchQuery
            search_query = SearchQuery(query)
            queryset = self.get_queryset().filter(
                search_vector=search_query,
                status='published'
            )
        else:
            # Fallback to icontains on SQLite
            queryset = self.get_queryset().filter(
                Q(title__icontains=query) | Q(content__icontains=query),
                status='published'
            )

        # Paginate results
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = KBArticleListSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = KBArticleListSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def featured(self, request):
        """
        Get featured articles.
        GET /api/v1/kb/articles/featured/
        """
        queryset = self.get_queryset().filter(
            status='published',
            featured=True
        ).order_by('-published_at')[:10]

        serializer = KBArticleListSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def popular(self, request):
        """
        Get most viewed articles.
        GET /api/v1/kb/articles/popular/?limit=10
        """
        limit = int(request.query_params.get('limit', 10))
        queryset = self.get_queryset().filter(
            status='published'
        ).order_by('-view_count')[:limit]

        serializer = KBArticleListSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def helpful(self, request):
        """
        Get most helpful articles.
        GET /api/v1/kb/articles/helpful/?limit=10
        """
        limit = int(request.query_params.get('limit', 10))
        queryset = self.get_queryset().filter(
            status='published'
        ).order_by('-helpful_count')[:limit]

        serializer = KBArticleListSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def pdf(self, request, pk=None):
        """Generate PDF for a KB article"""
        from reportlab.lib.pagesizes import letter
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image, HRFlowable, KeepTogether
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.enums import TA_LEFT, TA_CENTER
        from html.parser import HTMLParser
        from io import BytesIO
        from django.conf import settings
        import base64

        article = self.get_object()

        # --- HTML to ReportLab converter ---
        class HTMLToFlowables(HTMLParser):
            """Convert Quill HTML to ReportLab flowables"""

            def __init__(self, pdf_styles):
                super().__init__()
                self.pdf_styles = pdf_styles
                self.flowables = []
                self.current_text = ''
                self.tag_stack = []
                self.list_type = None  # 'ul' or 'ol'
                self.list_counter = 0
                self.in_pre = False

            def _flush_text(self, style_name='body'):
                """Emit accumulated text as a Paragraph"""
                text = self.current_text.strip()
                self.current_text = ''
                if text:
                    style = self.pdf_styles.get(style_name, self.pdf_styles['body'])
                    try:
                        self.flowables.append(Paragraph(text, style))
                    except Exception:
                        # If Paragraph fails (bad markup), strip all tags and try again
                        clean = re.sub(r'<[^>]+>', '', text)
                        if clean.strip():
                            self.flowables.append(Paragraph(clean, style))
                    self.flowables.append(Spacer(1, 3))
                elif not text and self.current_text == '':
                    pass  # Nothing to flush

            def handle_starttag(self, tag, attrs):
                attrs_dict = dict(attrs)
                tag_lower = tag.lower()

                if tag_lower in ('h1', 'h2', 'h3'):
                    self._flush_text()
                    self.tag_stack.append(tag_lower)
                elif tag_lower == 'p':
                    self._flush_text()
                    self.tag_stack.append('p')
                elif tag_lower in ('strong', 'b'):
                    self.current_text += '<b>'
                elif tag_lower in ('em', 'i'):
                    self.current_text += '<i>'
                elif tag_lower == 'u':
                    self.current_text += '<u>'
                elif tag_lower in ('s', 'strike', 'del'):
                    self.current_text += '<strike>'
                elif tag_lower == 'a':
                    href = attrs_dict.get('href', '')
                    self.current_text += f'<a href="{href}" color="blue">'
                elif tag_lower == 'br':
                    self.current_text += '<br/>'
                elif tag_lower == 'ul':
                    self._flush_text()
                    self.list_type = 'ul'
                    self.list_counter = 0
                elif tag_lower == 'ol':
                    self._flush_text()
                    self.list_type = 'ol'
                    self.list_counter = 0
                elif tag_lower == 'li':
                    self._flush_text()
                    self.list_counter += 1
                    if self.list_type == 'ol':
                        self.current_text = f'{self.list_counter}. '
                    else:
                        self.current_text = '\u2022 '
                    self.tag_stack.append('li')
                elif tag_lower == 'blockquote':
                    self._flush_text()
                    self.tag_stack.append('blockquote')
                elif tag_lower == 'pre':
                    self._flush_text()
                    self.in_pre = True
                    self.tag_stack.append('pre')
                elif tag_lower == 'code':
                    if not self.in_pre:
                        self.current_text += '<font face="Courier">'
                elif tag_lower == 'img':
                    self._flush_text()
                    src = attrs_dict.get('src', '')
                    if src.startswith('data:'):
                        try:
                            # Extract base64 data
                            header, data = src.split(',', 1)
                            img_data = base64.b64decode(data)
                            img_buffer = BytesIO(img_data)
                            img = Image(img_buffer, width=5*inch, height=3*inch, kind='proportional')
                            img.hAlign = 'LEFT'
                            self.flowables.append(img)
                            self.flowables.append(Spacer(1, 6))
                        except Exception:
                            self.flowables.append(Paragraph('[Image]', self.pdf_styles['body']))
                    elif src:
                        self.flowables.append(Paragraph(f'[Image: {src[:80]}]', self.pdf_styles['small']))
                elif tag_lower == 'hr':
                    self._flush_text()
                    self.flowables.append(HRFlowable(width='100%', thickness=0.5, color=colors.HexColor('#e0e0e0'), spaceBefore=6, spaceAfter=6))

            def handle_endtag(self, tag):
                tag_lower = tag.lower()

                if tag_lower in ('h1', 'h2', 'h3'):
                    self._flush_text(tag_lower)
                    if self.tag_stack and self.tag_stack[-1] == tag_lower:
                        self.tag_stack.pop()
                elif tag_lower == 'p':
                    # Check for empty paragraph (Quill's empty line)
                    text = self.current_text.strip()
                    if not text or text == '<br/>':
                        self.current_text = ''
                        self.flowables.append(Spacer(1, 6))
                    else:
                        if self.tag_stack and self.tag_stack[-1] == 'blockquote':
                            self._flush_text('blockquote')
                        else:
                            self._flush_text('body')
                    if self.tag_stack and self.tag_stack[-1] == 'p':
                        self.tag_stack.pop()
                elif tag_lower in ('strong', 'b'):
                    self.current_text += '</b>'
                elif tag_lower in ('em', 'i'):
                    self.current_text += '</i>'
                elif tag_lower == 'u':
                    self.current_text += '</u>'
                elif tag_lower in ('s', 'strike', 'del'):
                    self.current_text += '</strike>'
                elif tag_lower == 'a':
                    self.current_text += '</a>'
                elif tag_lower == 'li':
                    self._flush_text('list_item')
                    if self.tag_stack and self.tag_stack[-1] == 'li':
                        self.tag_stack.pop()
                elif tag_lower in ('ul', 'ol'):
                    self.list_type = None
                    self.list_counter = 0
                elif tag_lower == 'blockquote':
                    self._flush_text('blockquote')
                    if self.tag_stack and self.tag_stack[-1] == 'blockquote':
                        self.tag_stack.pop()
                elif tag_lower == 'pre':
                    self._flush_text('code')
                    self.in_pre = False
                    if self.tag_stack and self.tag_stack[-1] == 'pre':
                        self.tag_stack.pop()
                elif tag_lower == 'code':
                    if not self.in_pre:
                        self.current_text += '</font>'

            def handle_data(self, data):
                if self.in_pre:
                    # Preserve whitespace in code blocks
                    self.current_text += data.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                else:
                    self.current_text += data

            def handle_entityref(self, name):
                entities = {'amp': '&amp;', 'lt': '&lt;', 'gt': '&gt;', 'nbsp': ' ', 'quot': '"'}
                self.current_text += entities.get(name, f'&{name};')

            def handle_charref(self, name):
                try:
                    if name.startswith('x'):
                        char = chr(int(name[1:], 16))
                    else:
                        char = chr(int(name))
                    self.current_text += char
                except (ValueError, OverflowError):
                    self.current_text += f'&#{name};'

            def get_flowables(self):
                self._flush_text()
                return self.flowables

        # --- End HTML converter ---

        # Create PDF
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=0.4*inch, bottomMargin=0.85*inch)

        # Styles
        styles_base = getSampleStyleSheet()
        _unicode_base_fonts(styles_base)
        pdf_styles = {
            'title': ParagraphStyle('KBTitle', parent=styles_base['Heading1'], fontSize=20, textColor=colors.HexColor('#424242'), fontName='DejaVuSans-Bold', spaceAfter=6),
            'h1': ParagraphStyle('KBH1', parent=styles_base['Heading1'], fontSize=16, textColor=colors.HexColor('#424242'), fontName='DejaVuSans-Bold', spaceBefore=12, spaceAfter=6),
            'h2': ParagraphStyle('KBH2', parent=styles_base['Heading2'], fontSize=13, textColor=colors.HexColor('#424242'), fontName='DejaVuSans-Bold', spaceBefore=10, spaceAfter=4),
            'h3': ParagraphStyle('KBH3', parent=styles_base['Heading3'], fontSize=11, textColor=colors.HexColor('#424242'), fontName='DejaVuSans-Bold', spaceBefore=8, spaceAfter=4),
            'body': ParagraphStyle('KBBody', parent=styles_base['Normal'], fontSize=10, textColor=colors.HexColor('#333333'), fontName='DejaVuSans', leading=14, spaceAfter=2),
            'small': ParagraphStyle('KBSmall', parent=styles_base['Normal'], fontSize=8, textColor=colors.HexColor('#999999'), fontName='DejaVuSans', leading=11),
            'meta': ParagraphStyle('KBMeta', parent=styles_base['Normal'], fontSize=9, textColor=colors.HexColor('#666666'), fontName='DejaVuSans', leading=12),
            'list_item': ParagraphStyle('KBList', parent=styles_base['Normal'], fontSize=10, textColor=colors.HexColor('#333333'), fontName='DejaVuSans', leading=14, leftIndent=20, spaceAfter=2),
            'blockquote': ParagraphStyle('KBQuote', parent=styles_base['Normal'], fontSize=10, textColor=colors.HexColor('#555555'), fontName='DejaVuSans', leading=14, leftIndent=20, borderLeftWidth=3, borderLeftColor=colors.HexColor('#FFA500'), borderPadding=8, spaceAfter=4),
            'code': ParagraphStyle('KBCode', parent=styles_base['Normal'], fontSize=9, textColor=colors.HexColor('#333333'), fontName='Courier', leading=12, leftIndent=10, rightIndent=10, backColor=colors.HexColor('#f5f5f5'), borderPadding=8, spaceAfter=6),
            'footer': ParagraphStyle('KBFooter', parent=styles_base['Normal'], fontSize=7, textColor=colors.HexColor('#999999'), fontName='DejaVuSans', alignment=TA_CENTER),
        }

        # Footer callback
        article_num = article.article_number or ''
        def draw_kb_footer(canvas_obj, doc_obj):
            canvas_obj.saveState()
            page_width = letter[0]
            canvas_obj.setStrokeColor(colors.HexColor('#e0e0e0'))
            canvas_obj.line(doc_obj.leftMargin, 0.65*inch, page_width - doc_obj.rightMargin, 0.65*inch)
            canvas_obj.setFont('DejaVuSans', 7)
            canvas_obj.setFillColor(colors.HexColor('#999999'))
            canvas_obj.drawCentredString(page_width / 2, 0.48*inch, f'BMAsia Knowledge Base  |  {article_num}')
            canvas_obj.drawString(page_width - doc_obj.rightMargin - 30, 0.48*inch, f'Page {doc_obj.page}')
            canvas_obj.restoreState()

        elements = []

        # Logo
        logo_path = os.path.join(settings.BASE_DIR, 'crm_app', 'static', 'crm_app', 'images', 'bmasia_logo.png')
        try:
            if os.path.exists(logo_path):
                logo = Image(logo_path, width=140, height=56, kind='proportional')
                logo.hAlign = 'LEFT'
                elements.append(logo)
        except Exception:
            pass

        # Orange accent line
        elements.append(Spacer(1, 4))
        elements.append(HRFlowable(width='100%', thickness=2, color=colors.HexColor('#FFA500'), spaceAfter=10))

        # Title
        elements.append(Paragraph(article.title or 'Untitled Article', pdf_styles['title']))
        elements.append(Spacer(1, 4))

        # Metadata box
        meta_parts = []
        if article.article_number:
            meta_parts.append(f'<b>Article:</b> {article.article_number}')
        if article.category:
            meta_parts.append(f'<b>Category:</b> {article.category.name}')
        author_name = article.author.get_full_name() if article.author else 'Unknown'
        meta_parts.append(f'<b>Author:</b> {author_name}')
        if article.published_at:
            meta_parts.append(f'<b>Published:</b> {article.published_at.strftime("%d %B %Y")}')
        elif article.created_at:
            meta_parts.append(f'<b>Created:</b> {article.created_at.strftime("%d %B %Y")}')
        meta_parts.append(f'<b>Status:</b> {article.status.title()}')

        meta_text = '    |    '.join(meta_parts)
        meta_data = [[Paragraph(meta_text, pdf_styles['meta'])]]
        meta_table = Table(meta_data, colWidths=[doc.width])
        meta_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#fafafa')),
            ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#e0e0e0')),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
        ]))
        elements.append(meta_table)

        # Tags
        tags = article.tags.all()
        if tags:
            tag_names = ', '.join(t.name for t in tags)
            elements.append(Spacer(1, 4))
            elements.append(Paragraph(f'<b>Tags:</b> {tag_names}', pdf_styles['meta']))

        # Orange divider before content
        elements.append(Spacer(1, 8))
        elements.append(HRFlowable(width='100%', thickness=1, color=colors.HexColor('#FFA500'), spaceAfter=12))

        # Article content — convert HTML to flowables
        content = article.content or ''
        if content.strip():
            converter = HTMLToFlowables(pdf_styles)
            try:
                converter.feed(content)
                content_flowables = converter.get_flowables()
                elements.extend(content_flowables)
            except Exception:
                # Fallback: strip HTML and render as plain text
                plain_text = re.sub(r'<[^>]+>', '', content)
                if plain_text.strip():
                    elements.append(Paragraph(plain_text, pdf_styles['body']))
        else:
            elements.append(Paragraph('<i>No content</i>', pdf_styles['body']))

        # Attachments section
        attachments = article.attachments.all()
        if attachments:
            elements.append(Spacer(1, 16))
            att_section = []
            att_section.append(Paragraph('Attachments', pdf_styles['h3']))
            att_data = [['Filename', 'Size']]
            for att in attachments:
                size_str = f'{att.file_size / 1024:.1f} KB' if att.file_size and att.file_size < 1048576 else f'{att.file_size / 1048576:.1f} MB' if att.file_size else '-'
                att_data.append([Paragraph(att.filename or 'Unknown', pdf_styles['body']), size_str])
            att_table = Table(att_data, colWidths=[doc.width * 0.7, doc.width * 0.3])
            att_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f5f5f5')),
                ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 9),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('LINEBELOW', (0, 0), (-1, -1), 0.5, colors.HexColor('#eeeeee')),
            ]))
            att_section.append(att_table)
            elements.append(KeepTogether(att_section))

        # Article info footer
        elements.append(Spacer(1, 16))
        info_parts = []
        if article.view_count:
            info_parts.append(f'Views: {article.view_count}')
        ratio = article.get_helpfulness_ratio()
        if ratio is not None:
            info_parts.append(f'Helpfulness: {ratio:.0f}%')
        if article.updated_at:
            info_parts.append(f'Last updated: {article.updated_at.strftime("%d %B %Y")}')
        if info_parts:
            elements.append(Paragraph(' | '.join(info_parts), pdf_styles['small']))

        # Build PDF
        doc.build(elements, onFirstPage=draw_kb_footer, onLaterPages=draw_kb_footer)

        pdf_data = buffer.getvalue()
        buffer.close()

        # Sanitize filename
        safe_slug = re.sub(r'[^a-zA-Z0-9_\-]', '_', article.slug or 'article')[:60]
        safe_number = re.sub(r'[^a-zA-Z0-9_\-]', '_', article.article_number or 'KB')

        response = HttpResponse(pdf_data, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{safe_number}_{safe_slug}.pdf"'
        return response


class KBArticleViewViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Read-only ViewSet for KB article view analytics.
    Used for tracking and reporting purposes.
    """
    queryset = KBArticleView.objects.all().select_related('article', 'user')
    serializer_class = KBArticleViewSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['article', 'user', 'viewed_at']
    ordering = ['-viewed_at']


class KBArticleRatingViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing KB article ratings.
    Enforces unique constraint: one vote per user per article.
    """
    queryset = KBArticleRating.objects.all().select_related('article', 'user')
    serializer_class = KBArticleRatingSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['article', 'user', 'is_helpful']
    ordering = ['-created_at']

    def create(self, request, *args, **kwargs):
        """
        Create rating with validation for unique constraint.
        Auto-sets user from request.
        """
        # Auto-set user from request
        data = request.data.copy()
        data['user'] = request.user.id

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)


class KBArticleRelationViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing relationships between KB articles.
    Validates that articles cannot be related to themselves.
    """
    queryset = KBArticleRelation.objects.all().select_related('from_article', 'to_article')
    serializer_class = KBArticleRelationSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['from_article', 'to_article', 'relation_type']
    ordering = ['from_article', 'display_order']


class KBArticleAttachmentViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing KB article file attachments.
    Supports file uploads with metadata tracking.
    """
    queryset = KBArticleAttachment.objects.all().select_related('article', 'uploaded_by')
    serializer_class = KBArticleAttachmentSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['article']
    ordering = ['-uploaded_at']
    parser_classes = [MultiPartParser, FormParser]

    def create(self, request, *args, **kwargs):
        """
        Handle file upload with automatic metadata population.
        Auto-sets uploaded_by from request user.
        """
        # Validate file is present
        if 'file' not in request.FILES:
            return Response(
                {'error': 'file is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Auto-set uploaded_by
        data = request.data.copy()
        # uploaded_by is auto-set in serializer.create()

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)


class TicketKBArticleViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for linking KB articles to support tickets.
    Tracks which articles were helpful for resolving tickets.
    """
    queryset = TicketKBArticle.objects.all().select_related('ticket', 'article', 'linked_by')
    serializer_class = TicketKBArticleSerializer
    permission_classes = [IsAuthenticated, AgentKeepsToItsCases]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['ticket', 'article', 'is_helpful']
    ordering = ['-linked_at']

    def create(self, request, *args, **kwargs):
        """
        Create ticket-article link.
        Auto-sets linked_by from request user.
        """
        # Auto-set linked_by
        data = request.data.copy()
        # linked_by is auto-set in serializer.create()

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)


# ============================================================================
# Equipment Management ViewSets - REMOVED (replaced by simpler Device model)
# ============================================================================


class DeviceViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for Device model - simple device tracking.
    """
    queryset = Device.objects.select_related('company').prefetch_related('zones')
    serializer_class = DeviceSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['company', 'device_type']
    search_fields = ['name', 'model_info', 'notes']
    ordering_fields = ['name', 'created_at']
    ordering = ['name']

    @action(detail=False, methods=['get'])
    def by_company(self, request):
        """Get devices for a specific company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({'error': 'company_id required'}, status=400)
        devices = self.queryset.filter(company_id=company_id)
        serializer = self.get_serializer(devices, many=True)
        return Response(serializer.data)


# ============================================================
# Sales Automation ViewSets
# ============================================================

class ProspectSequenceViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    queryset = ProspectSequence.objects.prefetch_related('steps').all()
    serializer_class = ProspectSequenceSerializer
    permission_classes = [IsAuthenticated, PersonForConfigurationWrites]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ['trigger_type', 'is_active']
    search_fields = ['name', 'description']

    @action(detail=True, methods=['post'])
    def enroll(self, request, pk=None):
        """Manually enroll a contact in this sequence"""
        sequence = self.get_object()
        opportunity_id = request.data.get('opportunity_id')
        contact_id = request.data.get('contact_id')

        if not opportunity_id or not contact_id:
            return Response({'error': 'opportunity_id and contact_id are required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            opportunity = Opportunity.objects.get(pk=opportunity_id)
            contact = Contact.objects.get(pk=contact_id)
        except (Opportunity.DoesNotExist, Contact.DoesNotExist):
            return Response({'error': 'Opportunity or Contact not found'}, status=status.HTTP_404_NOT_FOUND)

        # Check for existing active enrollment
        existing = ProspectEnrollment.objects.filter(
            sequence=sequence, opportunity=opportunity, contact=contact, status='active'
        ).exists()
        if existing:
            return Response({'error': 'Contact is already enrolled in this sequence'}, status=status.HTTP_400_BAD_REQUEST)

        enrollment = ProspectEnrollment.objects.create(
            sequence=sequence,
            opportunity=opportunity,
            contact=contact,
            status='active',
            enrollment_source='manual',
        )

        # Schedule first step
        first_step = sequence.steps.order_by('step_number').first()
        if first_step:
            ProspectStepExecution.objects.create(
                enrollment=enrollment,
                step=first_step,
                scheduled_for=timezone.now() + timedelta(days=first_step.delay_days),
            )

        serializer = ProspectEnrollmentSerializer(enrollment)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ProspectEnrollmentViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    queryset = ProspectEnrollment.objects.select_related(
        'sequence', 'opportunity', 'opportunity__company', 'contact'
    ).prefetch_related('executions').all()
    serializer_class = ProspectEnrollmentSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ['status', 'sequence', 'opportunity', 'contact']
    search_fields = ['contact__name', 'opportunity__name', 'opportunity__company__name']

    @action(detail=True, methods=['post'])
    def pause(self, request, pk=None):
        """Pause an active enrollment"""
        enrollment = self.get_object()
        if enrollment.status != 'active':
            return Response({'error': 'Only active enrollments can be paused'}, status=status.HTTP_400_BAD_REQUEST)
        enrollment.status = 'paused'
        enrollment.paused_at = timezone.now()
        enrollment.pause_reason = request.data.get('reason', 'manual')
        enrollment.save()
        return Response(ProspectEnrollmentSerializer(enrollment).data)

    @action(detail=True, methods=['post'])
    def resume(self, request, pk=None):
        """Resume a paused enrollment"""
        enrollment = self.get_object()
        if enrollment.status != 'paused':
            return Response({'error': 'Only paused enrollments can be resumed'}, status=status.HTTP_400_BAD_REQUEST)
        enrollment.status = 'active'
        enrollment.paused_at = None
        enrollment.pause_reason = ''
        enrollment.save()
        # Re-schedule the next pending step from now
        next_exec = enrollment.executions.filter(status='pending').order_by('scheduled_for').first()
        if next_exec:
            next_exec.scheduled_for = timezone.now()
            next_exec.save()
        return Response(ProspectEnrollmentSerializer(enrollment).data)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Cancel an enrollment"""
        enrollment = self.get_object()
        if enrollment.status in ('completed', 'cancelled'):
            return Response({'error': 'Enrollment is already finished'}, status=status.HTTP_400_BAD_REQUEST)
        enrollment.status = 'cancelled'
        enrollment.cancelled_at = timezone.now()
        enrollment.save()
        # Cancel all pending executions
        enrollment.executions.filter(status__in=['pending', 'pending_approval']).update(status='skipped')
        return Response(ProspectEnrollmentSerializer(enrollment).data)


class ProspectReplyViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = ProspectReply.objects.select_related(
        'enrollment', 'enrollment__sequence', 'enrollment__opportunity',
        'enrollment__opportunity__company', 'enrollment__contact',
        'email_log', 'task_created',
    ).all()
    serializer_class = ProspectReplySerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['enrollment', 'classification', 'needs_human_review']
    search_fields = ['from_email', 'subject']
    ordering_fields = ['received_at', 'classification']
    ordering = ['-received_at']


class AIEmailDraftViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    queryset = AIEmailDraft.objects.select_related(
        'execution', 'execution__enrollment', 'execution__enrollment__opportunity',
        'execution__enrollment__opportunity__company', 'execution__enrollment__contact',
        'execution__enrollment__sequence', 'execution__step', 'reviewer'
    ).all()
    serializer_class = AIEmailDraftSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['status']

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """Approve an AI draft and send the email"""
        draft = self.get_object()
        if draft.status != 'pending_review':
            return Response({'error': 'Only pending drafts can be approved'}, status=status.HTTP_400_BAD_REQUEST)
        stopped = contact_stopped_reply(draft.execution.enrollment.contact)
        if stopped:
            return stopped

        return self._send_once(request, draft, 'approved')

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        """Reject an AI draft"""
        draft = self.get_object()
        if draft.status != 'pending_review':
            return Response({'error': 'Only pending drafts can be rejected'}, status=status.HTTP_400_BAD_REQUEST)

        if not claim_review(draft, 'rejected', request.user):
            return Response({'error': 'Only pending drafts can be rejected'}, status=status.HTTP_400_BAD_REQUEST)

        # Skip the step and go on, unless the step was already closed (its enrolment was cancelled)
        execution = draft.execution
        if close_step(draft):
            if request.data.get('pause_sequence', False):
                enrollment = execution.enrollment
                enrollment.status = 'paused'
                enrollment.paused_at = timezone.now()
                enrollment.pause_reason = 'manual'
                enrollment.save()
            else:
                self._schedule_next_step(execution.enrollment, execution.step)

        return Response(AIEmailDraftSerializer(draft).data)

    @action(detail=True, methods=['post'])
    def edit_and_approve(self, request, pk=None):
        """Edit the draft content and then approve + send"""
        draft = self.get_object()
        if draft.status != 'pending_review':
            return Response({'error': 'Only pending drafts can be edited'}, status=status.HTTP_400_BAD_REQUEST)
        stopped = contact_stopped_reply(draft.execution.enrollment.contact)
        if stopped:
            return stopped

        return self._send_once(request, draft, 'edited', edited_subject=request.data.get('subject') or '',
                               edited_body_html=request.data.get('body_html') or '')

    def _send_once(self, request, draft, new_status, **changes):
        """Claim the draft, send it, and offer it again only if it certainly was not sent.

        See crm_app/services/ai_draft_sending.py. Sending again goes through approve or
        edit_and_approve like the first time, so their checks apply to it too.
        """
        from .services.email_service import EmailService

        execution = draft.execution
        enrollment = execution.enrollment
        if execution.status == 'sent':
            return Response({'error': 'This email has already been sent.'}, status=status.HTTP_400_BAD_REQUEST)
        if execution.status != 'pending_approval':
            return Response({'error': f'This step of the sequence is not waiting for approval (it is '
                                      f'{execution.get_status_display().lower()}), so its email is not sent.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if not enrollment.contact.email:
            return Response({'error': 'This contact has no email address. Add one, then send the draft.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if not claim_sending(draft, new_status, request.user, **changes):
            return Response({'error': 'This draft has already been handled.'}, status=status.HTTP_400_BAD_REQUEST)

        connection = WatchedConnection()
        body = draft.get_final_body()
        try:
            reported_sent, detail = EmailService().send_email(
                to_email=enrollment.contact.email,
                subject=draft.get_final_subject(),
                body_html=body,
                body_text=re.sub(r'<[^>]+>', '', body),
                company=enrollment.opportunity.company,
                contact=enrollment.contact,
                email_type='sequence',
                smtp_connection=connection,
            )
        except Exception as e:
            reported_sent, detail = False, internal_error_text(request, e, 'Failed to send email')

        # Sent when either of the two says so: a wrong 'sent' costs a follow-up, a wrong 'not sent' a second email.
        result = connection.SENT if reported_sent else connection.result
        if result == connection.NOT_SENT:
            message = f'The email was not sent. The draft is back in the review list, so you can send it again. {detail}'
            try:
                offer_again(draft, message)
            except Exception as e:
                message = internal_error_text(
                    request, e, 'The email was not sent, but the draft could not be put back in the review list')
            return Response({'error': message}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        if result == connection.UNKNOWN:
            # The claim already left this note on the step.
            return Response({'error': f'{MAY_HAVE_BEEN_SENT} {detail}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        try:
            execution.status = 'sent'
            execution.executed_at = timezone.now()
            execution.error_message = ''
            execution.email_log_id = connection.email_log_id  # for reply matching
            execution.save(update_fields=['status', 'executed_at', 'error_message', 'email_log', 'updated_at'])
            self._schedule_next_step(enrollment, execution.step)
        except Exception as e:
            return Response({'error': internal_error_text(
                request, e, 'The email was sent, but the next step of the sequence could not be prepared')},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response(AIEmailDraftSerializer(draft).data)

    @action(detail=False, methods=['get'])
    def pending_count(self, request):
        """Get count of pending drafts (for sidebar badge)"""
        count = AIEmailDraft.objects.filter(status='pending_review', expires_at__gt=timezone.now()).count()
        return Response({'count': count})

    def _schedule_next_step(self, enrollment, current_step):
        """Schedule the next step in the sequence after the current one"""
        next_step = enrollment.sequence.steps.filter(
            step_number__gt=current_step.step_number
        ).order_by('step_number').first()

        if next_step:
            enrollment.current_step = current_step.step_number
            enrollment.save()
            ProspectStepExecution.objects.create(
                enrollment=enrollment,
                step=next_step,
                scheduled_for=timezone.now() + timedelta(days=next_step.delay_days),
            )
        else:
            # Sequence complete
            enrollment.status = 'completed'
            enrollment.completed_at = timezone.now()
            enrollment.current_step = current_step.step_number
            enrollment.save()


class ClientTechDetailViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for ClientTechDetail model — per-outlet technical specifications.
    Stores remote access IDs, PC specs, audio equipment, etc.
    """
    queryset = ClientTechDetail.objects.select_related('company', 'zone')
    serializer_class = ClientTechDetailSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['company', 'zone', 'system_type', 'platform_type']
    search_fields = ['outlet_name', 'company__name', 'anydesk_id', 'teamviewer_id', 'comments']
    ordering_fields = ['outlet_name', 'company__name', 'created_at']
    ordering = ['company__name', 'outlet_name']

    @action(detail=False, methods=['get'])
    def stats(self, request):
        """Get summary counts for tech details (respects filters)"""
        qs = self.filter_queryset(self.get_queryset())
        return Response({
            'total_zones': qs.count(),
            'total_clients': qs.values('company').distinct().count(),
        })

    @action(detail=False, methods=['get'])
    def by_company(self, request):
        """Get tech details for a specific company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({'error': 'company_id required'}, status=400)
        details = self.queryset.filter(company_id=company_id)
        serializer = self.get_serializer(details, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def clone(self, request, pk=None):
        """Duplicate a tech detail record — copies all fields except id, zone, outlet_name."""
        source = self.get_object()
        clone_fields = {}
        skip = {'id', 'created_at', 'updated_at', 'zone', 'zone_id'}
        for field in source._meta.fields:
            if field.name in skip:
                continue
            if field.name == 'outlet_name':
                clone_fields[field.name] = f"{getattr(source, field.name)} (Copy)"
            else:
                clone_fields[field.name] = getattr(source, field.name)
        new_detail = ClientTechDetail.objects.create(**clone_fields)
        serializer = self.get_serializer(new_detail)
        return Response(serializer.data, status=201)

    @action(detail=True, methods=['get'])
    def pdf(self, request, pk=None):
        """Generate PDF for a client tech detail record"""
        from reportlab.lib.pagesizes import letter
        from reportlab.lib import colors
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image, HRFlowable, KeepTogether
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.enums import TA_LEFT, TA_CENTER
        from io import BytesIO
        from django.conf import settings

        detail = self.get_object()
        company = detail.company

        # Helper to show '-' for empty values
        def val(v):
            return str(v).strip() if v and str(v).strip() else '-'

        # System type display
        system_type_display = {'single': 'Single System', 'multi': 'Multi System'}.get(detail.system_type, val(detail.system_type))
        platform_type_display = {'soundtrack': 'Soundtrack Your Brand', 'beatbreeze': 'Beat Breeze', 'bms': 'BMS', 'dm': 'DM'}.get(detail.platform_type, val(detail.platform_type))
        syb_account_display = {'essential': 'Essential', 'unlimited': 'Unlimited'}.get(detail.syb_account_type, val(detail.syb_account_type))

        def fmt_date(d):
            return d.strftime('%d/%m/%Y') if d else '-'

        # Create PDF buffer
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=0.4*inch, bottomMargin=0.75*inch)

        # Styles
        styles = getSampleStyleSheet()
        _unicode_base_fonts(styles)
        title_style = ParagraphStyle('TechTitle', parent=styles['Heading1'], fontSize=20, textColor=colors.HexColor('#424242'), fontName='DejaVuSans-Bold', spaceAfter=4, alignment=TA_CENTER)
        section_style = ParagraphStyle('TechSection', parent=styles['Heading2'], fontSize=12, textColor=colors.HexColor('#FFA500'), fontName='DejaVuSans-Bold', spaceBefore=14, spaceAfter=6)
        label_style = ParagraphStyle('TechLabel', parent=styles['Normal'], fontSize=9, textColor=colors.HexColor('#757575'), fontName='DejaVuSans-Bold', leading=12)
        value_style = ParagraphStyle('TechValue', parent=styles['Normal'], fontSize=9, textColor=colors.HexColor('#424242'), fontName='DejaVuSans', leading=12)
        mono_style = ParagraphStyle('TechMono', parent=styles['Normal'], fontSize=9, textColor=colors.HexColor('#424242'), fontName='Courier', leading=12)
        footer_style = ParagraphStyle('TechFooter', parent=styles['Normal'], fontSize=7, textColor=colors.HexColor('#999999'), fontName='DejaVuSans', alignment=TA_CENTER)

        elements = []

        # Logo
        logo_path = os.path.join(settings.BASE_DIR, 'crm_app', 'static', 'crm_app', 'images', 'bmasia_logo.png')
        try:
            if os.path.exists(logo_path):
                logo = Image(logo_path, width=140, height=56, kind='proportional')
                logo.hAlign = 'LEFT'
                elements.append(logo)
        except Exception:
            pass

        # Orange accent line
        elements.append(Spacer(1, 4))
        elements.append(HRFlowable(width='100%', thickness=2, color=colors.HexColor('#FFA500'), spaceAfter=10))

        # Title
        elements.append(Paragraph('CLIENT TECHNICAL DETAILS', title_style))
        elements.append(Spacer(1, 6))

        # Metadata bar - Company / Outlet / Zone
        zone_name = detail.zone.name if detail.zone else '-'
        meta_data = [
            ['Company', 'Outlet / Zone Name', 'Zone'],
            [Paragraph(val(company.name), value_style), Paragraph(val(detail.outlet_name), value_style), Paragraph(zone_name, value_style)]
        ]
        meta_table = Table(meta_data, colWidths=[doc.width * 0.4, doc.width * 0.35, doc.width * 0.25])
        meta_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#FFA500')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONT', (0, 0), (-1, 0), 'DejaVuSans-Bold', 9),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 6),
            ('TOPPADDING', (0, 0), (-1, 0), 6),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 5),
            ('TOPPADDING', (0, 1), (-1, -1), 5),
            ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#fafafa')),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e0e0e0')),
        ]))
        elements.append(meta_table)
        elements.append(Spacer(1, 10))

        # Helper to build a section
        def build_section(title, rows, use_mono=False):
            """Build a section with heading + label/value table"""
            section_elements = []
            section_elements.append(Paragraph(title, section_style))

            table_data = []
            for label, value in rows:
                vs = mono_style if use_mono else value_style
                table_data.append([
                    Paragraph(label, label_style),
                    Paragraph(val(value), vs)
                ])

            if table_data:
                t = Table(table_data, colWidths=[160, doc.width - 160])
                style_cmds = [
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('LINEBELOW', (0, 0), (-1, -2), 0.5, colors.HexColor('#eeeeee')),
                ]
                # Alternating row backgrounds
                for i in range(len(table_data)):
                    if i % 2 == 1:
                        style_cmds.append(('BACKGROUND', (0, i), (-1, i), colors.HexColor('#f5f5f5')))
                t.setStyle(TableStyle(style_cmds))
                section_elements.append(t)

            return KeepTogether(section_elements)

        # Section 1: Remote Access
        elements.append(build_section('Remote Access', [
            ('AnyDesk ID', detail.anydesk_id),
            ('TeamViewer ID', detail.teamviewer_id),
            ('UltraViewer ID', detail.ultraviewer_id),
            ('Other Remote ID', detail.other_remote_id),
        ], use_mono=True))

        # Section 2: System Configuration
        elements.append(build_section('System Configuration', [
            ('Platform Type', platform_type_display),
            ('SYB Account Type', syb_account_display),
            ('System Type', system_type_display),
            ('Soundcard Channel', detail.soundcard_channel),
            ('BMS License', detail.bms_license),
            ('Additional Hardware', detail.additional_hardware),
        ]))

        # Section 2b: Dates & Licensing
        elements.append(build_section('Dates & Licensing', [
            ('Install Date', fmt_date(detail.install_date)),
            ('Commencement Date', fmt_date(detail.commencement_date)),
            ('Activation Date (SYB)', fmt_date(detail.activation_date)),
            ('LIM Source', detail.lim_source),
            ('Expiry Date', fmt_date(detail.expiry_date)),
        ]))

        # Section 3: PC Specifications
        elements.append(build_section('PC Specifications', [
            ('PC Name', detail.pc_name),
            ('Operating System', detail.operating_system),
            ('OS Type', detail.os_type),
            ('Make / Brand', detail.pc_make),
            ('Model', detail.pc_model),
            ('PC Type', detail.pc_type),
            ('RAM', detail.ram),
            ('CPU Type', detail.cpu_type),
            ('CPU Speed', detail.cpu_speed),
            ('CPU Cores', detail.cpu_cores),
            ('HDD C:', detail.hdd_c),
            ('HDD D:', detail.hdd_d),
            ('Network Type', detail.network_type),
        ]))

        # Section 4: Audio Equipment
        elements.append(build_section('Audio Equipment', [
            ('Amplifiers', detail.amplifiers),
            ('Distribution', detail.distribution),
            ('Speakers', detail.speakers),
            ('Other Equipment', detail.other_equipment),
        ]))

        # Section 5: Links
        link_rows = []
        if detail.music_spec_link:
            link_rows.append(('Music Spec Link', detail.music_spec_link))
        else:
            link_rows.append(('Music Spec Link', '-'))
        if detail.syb_schedules_link:
            link_rows.append(('SYB Schedules Link', detail.syb_schedules_link))
        else:
            link_rows.append(('SYB Schedules Link', '-'))
        elements.append(build_section('Links', link_rows))

        # Section 6: Notes
        elements.append(build_section('Notes', [
            ('Comments', detail.comments),
        ]))

        # Footer
        elements.append(Spacer(1, 20))
        elements.append(HRFlowable(width='100%', thickness=0.5, color=colors.HexColor('#e0e0e0'), spaceAfter=6))
        generated_at = timezone.now().strftime('%d %B %Y, %H:%M UTC')
        elements.append(Paragraph(f'BMAsia — Generated {generated_at}', footer_style))

        # Build PDF
        doc.build(elements)

        # Return PDF response
        pdf_data = buffer.getvalue()
        buffer.close()

        # Sanitize filename
        safe_company = re.sub(r'[^a-zA-Z0-9_\-]', '_', company.name or 'Unknown')[:50]
        safe_outlet = re.sub(r'[^a-zA-Z0-9_\-]', '_', detail.outlet_name or 'Unknown')[:50]

        response = HttpResponse(pdf_data, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="TechDetail_{safe_company}_{safe_outlet}.pdf"'
        return response


class ZoneViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """ViewSet for Zone model with company filtering"""
    queryset = Zone.objects.select_related('company')
    serializer_class = ZoneSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['company', 'platform', 'status']
    search_fields = ['name', 'company__name']
    ordering = ['company__name', 'name']

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action == 'list':
            # Device and contract links once per page (no per-row queries).
            from crm_app.services.list_querysets import zone_list_queryset
            queryset = zone_list_queryset(queryset)
        return queryset

    @action(detail=False, methods=['get'])
    def by_company(self, request):
        """Get zones filtered by company - for equipment form dropdown"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response(
                {'error': 'company_id parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        zones = self.queryset.filter(company_id=company_id)
        serializer = self.get_serializer(zones, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'], url_path='contracts')
    def get_contracts(self, request, pk=None):
        """
        Get all contracts (active and historical) for this zone.

        GET /api/v1/zones/{id}/contracts/
        Query params:
        - active: true/false (filter by is_active)

        Returns: List of ContractZone relationships
        """
        zone = self.get_object()

        # Filter by active status if specified
        active_filter = request.query_params.get('active')
        if active_filter is not None:
            is_active = active_filter.lower() == 'true'
            queryset = zone.zone_contracts.filter(is_active=is_active)
        else:
            queryset = zone.zone_contracts.all()

        queryset = queryset.select_related('contract', 'zone').order_by('-start_date')
        serializer = ContractZoneSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['post'], url_path='sync-all', permission_classes=[StaffOrTechOnWebsite])
    def sync_all(self, request):
        """
        Trigger manual sync for all Soundtrack zones across all companies.

        POST /api/v1/zones/sync-all/

        Returns: Number of zones synced and errors encountered
        """
        from crm_app.services.soundtrack_api import soundtrack_api
        synced, errors = soundtrack_api.sync_all_zones()
        return Response({
            'synced': synced,
            'errors': errors,
            'message': f'Synced {synced} zones with {errors} errors'
        })

    @action(detail=True, methods=['post'], permission_classes=[StaffOrTechOnWebsite])
    def sync(self, request, pk=None):
        """
        Sync single company's zones from Soundtrack API.

        POST /api/v1/zones/{zone_id}/sync/

        Returns: Number of zones synced and errors for this company
        """
        zone = self.get_object()
        company = zone.company
        if not company.soundtrack_account_id:
            return Response(
                {'error': f'Company "{company.name}" has no Soundtrack account ID configured'},
                status=status.HTTP_400_BAD_REQUEST
            )
        from crm_app.services.soundtrack_api import soundtrack_api
        synced, errors = soundtrack_api.sync_company_zones(company)
        return Response({
            'synced': synced,
            'errors': errors,
            'message': f'Synced {synced} zones for {company.name} with {errors} errors'
        })

    @action(detail=False, methods=['get'], url_path='preview-zones')
    def preview_zones(self, request):
        """
        Preview zones from Soundtrack API without saving to database.

        GET /api/v1/zones/preview-zones/?account_id=<soundtrack_account_id>

        Query params:
        - account_id: Soundtrack account ID (required)

        Returns: List of zones from API (not saved to database)
        """
        account_id = request.query_params.get('account_id')
        if not account_id:
            return Response(
                {'error': 'account_id query parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        from crm_app.services.soundtrack_api import soundtrack_api
        try:
            zones = soundtrack_api.preview_zones(account_id)
            return Response({
                'zones': zones,
                'count': len(zones),
                'message': f'Found {len(zones)} zones for account {account_id}'
            })
        except Exception as e:
            return Response(
                {'error': internal_error_text(request, e, 'Failed to fetch zones')},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['get'], url_path='orphaned')
    def orphaned(self, request):
        """
        List all orphaned zones (zones in database but not in Soundtrack API).

        GET /api/v1/zones/orphaned/

        Returns: List of orphaned zones
        """
        orphaned_zones = self.queryset.filter(is_orphaned=True)
        serializer = self.get_serializer(orphaned_zones, many=True)
        return Response({
            'zones': serializer.data,
            'count': orphaned_zones.count(),
            'message': f'Found {orphaned_zones.count()} orphaned zones'
        })

    @action(detail=True, methods=['delete'], url_path='hard-delete', permission_classes=[StaffOrAdminOnWebsite])
    def hard_delete(self, request, pk=None):
        """
        Permanently delete an orphaned zone.
        Only allows deleting zones marked as orphaned and with no active contracts.

        DELETE /api/v1/zones/{zone_id}/hard-delete/

        Returns: Success message or error
        """
        zone = self.get_object()

        # Check if zone is orphaned
        if not zone.is_orphaned:
            return Response(
                {'error': 'Can only hard delete orphaned zones. This zone is not marked as orphaned.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check if zone has active contracts
        active_contracts = zone.zone_contracts.filter(is_active=True).count()
        if active_contracts > 0:
            return Response(
                {'error': f'Cannot delete zone with {active_contracts} active contract(s). Please terminate contracts first.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Safe to delete
        zone_name = zone.name
        zone_id = str(zone.id)
        zone.delete()

        return Response({
            'message': f'Successfully deleted orphaned zone: {zone_name}',
            'zone_id': zone_id
        })

    @action(detail=False, methods=['get'], url_path='health-summary')
    def health_summary(self, request):
        """
        Get aggregated zone health metrics.

        GET /api/v1/zones/health-summary/?company=<uuid>

        Returns: status counts, sync health, companies with offline zones
        """
        from django.db.models import Count, Q, Min
        from django.utils import timezone as tz
        import datetime

        queryset = Zone.objects.all()
        company_id = request.query_params.get('company')
        if company_id:
            queryset = queryset.filter(company_id=company_id)

        now = tz.now()
        last_24h = now - datetime.timedelta(hours=24)

        # Status counts
        status_counts = dict(queryset.values_list('status').annotate(count=Count('id')).values_list('status', 'count'))

        # Sync health
        total_soundtrack = queryset.filter(platform='soundtrack').count()
        synced_last_24h = queryset.filter(platform='soundtrack', last_api_sync__gte=last_24h).count()
        never_synced = queryset.filter(platform='soundtrack', last_api_sync__isnull=True).count()
        oldest_sync = queryset.filter(platform='soundtrack', last_api_sync__isnull=False).aggregate(
            oldest=Min('last_api_sync')
        )['oldest']

        # Companies with offline zones
        companies_with_offline = queryset.filter(
            status='offline'
        ).values('company').distinct().count()

        # Orphaned count
        orphaned_count = queryset.filter(is_orphaned=True).count()

        return Response({
            'status_counts': {
                'online': status_counts.get('online', 0),
                'offline': status_counts.get('offline', 0),
                'no_device': status_counts.get('no_device', 0),
                'expired': status_counts.get('expired', 0),
                'pending': status_counts.get('pending', 0),
                'cancelled': status_counts.get('cancelled', 0),
            },
            'total': queryset.count(),
            'sync_health': {
                'total_soundtrack': total_soundtrack,
                'synced_last_24h': synced_last_24h,
                'never_synced': never_synced,
                'oldest_sync': oldest_sync.isoformat() if oldest_sync else None,
            },
            'companies_with_offline': companies_with_offline,
            'orphaned_count': orphaned_count,
        })

    @action(detail=False, methods=['get'], url_path='check-overlaps')
    def check_overlaps(self, request):
        """
        Check if zones are already assigned to other active contracts.

        GET /api/v1/zones/check-overlaps/?zone_ids=uuid1,uuid2&exclude_contract=uuid

        Returns: list of conflicting zone assignments
        """
        zone_ids_param = request.query_params.get('zone_ids', '')
        exclude_contract = request.query_params.get('exclude_contract', '')

        if not zone_ids_param:
            return Response([])

        zone_ids = [z.strip() for z in zone_ids_param.split(',') if z.strip()]

        conflicts = []
        for zone_id in zone_ids:
            # Find active ContractZone assignments for this zone
            active_assignments = ContractZone.objects.filter(
                zone_id=zone_id,
                is_active=True,
                contract__status__in=['Active', 'Pending']
            ).select_related('contract', 'zone')

            if exclude_contract:
                active_assignments = active_assignments.exclude(contract_id=exclude_contract)

            for assignment in active_assignments:
                conflicts.append({
                    'zone_id': str(assignment.zone_id),
                    'zone_name': assignment.zone.name,
                    'conflicting_contract_id': str(assignment.contract_id),
                    'conflicting_contract_number': assignment.contract.contract_number,
                })

        return Response(conflicts)


class StaticDocumentViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing static documents (standard T&Cs, etc.)
    """
    queryset = StaticDocument.objects.all()
    serializer_class = StaticDocumentSerializer
    permission_classes = [IsAuthenticated, PersonForConfigurationWrites]  # hardened 2026-07-02: was AllowAny — anon could POST forged legal T&Cs served on every contract pack
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['document_type', 'is_active']
    search_fields = ['name', 'description']
    ordering_fields = ['name', 'version', 'effective_date', 'created_at']
    ordering = ['-created_at']

    @action(detail=True, methods=['get'])
    def download(self, request, pk=None):
        """Download the PDF file"""
        document = self.get_object()

        if not document.file:
            return Response(
                {'error': 'No file attached to this document'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Return the file as an attachment
        from django.http import FileResponse
        import os

        file_path = document.file.path
        if not os.path.exists(file_path):
            return Response(
                {'error': 'File not found on server'},
                status=status.HTTP_404_NOT_FOUND
            )

        response = FileResponse(
            open(file_path, 'rb'),
            content_type='application/pdf'
        )
        response['Content-Disposition'] = f'attachment; filename="{document.name}_v{document.version}.pdf"'
        return response


# ============================================================================
# Contract Content Management ViewSets
# ============================================================================

class ContractTemplateViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for ContractTemplate model.
    Manages reusable contract content templates (preamble, payment, activation).
    """
    queryset = ContractTemplate.objects.all()
    serializer_class = ContractTemplateSerializer
    permission_classes = [IsAuthenticated, PersonForConfigurationWrites]
    # Cira creates and updates contract templates (crm_app.agent_policy); the same holds here as in MCP.
    agent_write_collection = 'contracttemplate'
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['template_type', 'is_default', 'is_active']
    search_fields = ['name', 'content']
    ordering_fields = ['name', 'version', 'created_at']
    ordering = ['template_type', 'name']


class ServicePackageItemViewSet(viewsets.ReadOnlyModelViewSet):
    """
    ViewSet for ServicePackageItem model (read-only).
    Lists available service package items for contracts.
    """
    queryset = ServicePackageItem.objects.all().order_by('display_order', 'name')
    serializer_class = ServicePackageItemSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['is_standard']
    search_fields = ['name', 'description']
    ordering_fields = ['name', 'display_order']


class CorporatePdfTemplateViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for CorporatePdfTemplate model.
    Manages company-specific PDF templates for contracts.
    """
    queryset = CorporatePdfTemplate.objects.select_related('company')
    serializer_class = CorporatePdfTemplateSerializer
    permission_classes = [IsAuthenticated, PersonForConfigurationWrites]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['company', 'template_format', 'use_corporate_branding']
    search_fields = ['name', 'company__name']
    ordering_fields = ['name', 'created_at']
    ordering = ['company__name', 'name']


class ContractDocumentViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for ContractDocument model.
    Manages uploaded contract documents (PDFs, scans, etc.).
    Auto-sets uploaded_by from request user on create.
    """
    queryset = ContractDocument.objects.select_related('contract', 'uploaded_by')
    serializer_class = ContractDocumentSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['contract', 'document_type', 'is_official', 'is_signed']
    search_fields = ['title', 'contract__contract_number', 'notes']
    ordering_fields = ['uploaded_at', 'signed_date']
    ordering = ['-uploaded_at']

    def get_queryset(self):
        """Filter by contract when contract param is provided"""
        qs = ContractDocument.objects.select_related('contract', 'uploaded_by')
        contract_id = self.request.query_params.get('contract')
        if contract_id:
            qs = qs.filter(contract_id=contract_id)
        return qs

    def perform_create(self, serializer):
        """Auto-set uploaded_by from request user"""
        serializer.save(uploaded_by=self.request.user)


# ============================================================================
# Settings ViewSets
# ============================================================================

class SeasonalTriggerDateViewSet(GuardedDestroyMixin, viewsets.ModelViewSet):
    """
    ViewSet for SeasonalTriggerDate model.
    Manages variable holiday trigger dates for seasonal email campaigns.
    Frontend settings page can use this to configure CNY, Ramadan, Loy Krathong dates.
    """
    queryset = SeasonalTriggerDate.objects.select_related('updated_by').order_by('-year', 'holiday_type')
    serializer_class = SeasonalTriggerDateSerializer
    permission_classes = [IsAuthenticated, PersonForConfigurationWrites]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['holiday_type', 'year']
    ordering_fields = ['year', 'trigger_date', 'holiday_type']
    ordering = ['-year', 'trigger_date']

    def perform_create(self, serializer):
        """Auto-set updated_by from request user"""
        serializer.save(updated_by=self.request.user)

    def perform_update(self, serializer):
        """Auto-set updated_by from request user on update"""
        serializer.save(updated_by=self.request.user)


# ============================================================================
# Revenue Dashboard ViewSet
# ============================================================================

class RevenueViewSet(viewsets.ViewSet):
    """
    ViewSet for Revenue Dashboard API endpoints.
    Provides aggregated revenue data, targets, and year-over-year comparisons.

    Endpoints:
    - GET /api/v1/revenue/ - List monthly snapshots (supports filtering by year, month, currency, billing_entity, category)
    - GET /api/v1/revenue/monthly/?year=2026&currency=USD&billing_entity=bmasia_hk - Monthly grid data
    - GET /api/v1/revenue/targets/ - List targets
    - POST /api/v1/revenue/targets/ - Create/update targets
    - GET /api/v1/revenue/year-over-year/?year=2026&compare_year=2025 - YoY comparison
    - GET /api/v1/revenue/events/ - List revenue events
    """
    # Reads: the finance role. Writes: the finance role and a person signed in to the website.
    permission_classes = [IsAuthenticated, IsFinanceOrAdmin, WritesOnWebsite]

    @action(detail=False, methods=['get'], url_path='monthly')
    def monthly(self, request):
        """
        GET /api/v1/revenue/monthly/?year=2026&currency=USD&billing_entity=bmasia_hk

        Returns monthly revenue grid data aggregated by category (new/renewal/addon/churn).
        Supports filtering by year, currency, and billing entity.

        Response format:
        {
            "year": 2026,
            "currency": "USD",
            "billing_entity": "bmasia_hk",
            "months": [
                {
                    "month": 1,
                    "new": {"count": 5, "value": 50000.00},
                    "renewal": {"count": 10, "value": 100000.00},
                    "addon": {"count": 2, "value": 10000.00},
                    "churn": {"count": 1, "value": -20000.00}
                },
                ...
            ]
        }
        """
        year = request.query_params.get('year', business_today().year)
        currency = request.query_params.get('currency', 'USD')
        billing_entity = request.query_params.get('billing_entity', 'bmasia_hk')

        try:
            year = int(year)
        except ValueError:
            return Response(
                {"error": "Invalid year parameter"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Query snapshots for the given year, currency, and billing entity
        snapshots = MonthlyRevenueSnapshot.objects.filter(
            year=year,
            currency=currency,
            billing_entity=billing_entity
        ).order_by('month', 'category')

        # Aggregate data by month
        monthly_data = {}
        for snapshot in snapshots:
            month = snapshot.month
            if month not in monthly_data:
                monthly_data[month] = {
                    'month': month,
                    'new': {'count': 0, 'value': 0},
                    'renewal': {'count': 0, 'value': 0},
                    'addon': {'count': 0, 'value': 0},
                    'churn': {'count': 0, 'value': 0}
                }

            category = snapshot.category
            monthly_data[month][category] = {
                'count': snapshot.contract_count,
                'value': float(snapshot.contracted_value)
            }

        # Convert to list and sort by month
        months = [monthly_data[m] for m in sorted(monthly_data.keys())]

        return Response({
            'year': year,
            'currency': currency,
            'billing_entity': billing_entity,
            'months': months
        })

    @action(detail=False, methods=['get', 'post'], url_path='targets')
    def targets(self, request):
        """
        GET /api/v1/revenue/targets/?year=2026&currency=USD&billing_entity=bmasia_hk
        Returns revenue targets for the specified filters.

        POST /api/v1/revenue/targets/
        Create or update revenue targets (bulk upsert).
        Expects array of target objects with year, month, category, currency, billing_entity.
        """
        if request.method == 'GET':
            year = request.query_params.get('year')
            currency = request.query_params.get('currency')
            billing_entity = request.query_params.get('billing_entity')

            queryset = MonthlyRevenueTarget.objects.select_related('created_by').all()

            if year:
                try:
                    queryset = queryset.filter(year=int(year))
                except ValueError:
                    return Response(
                        {"error": "Invalid year parameter"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            if currency:
                queryset = queryset.filter(currency=currency)

            if billing_entity:
                queryset = queryset.filter(billing_entity=billing_entity)

            queryset = queryset.order_by('year', 'month', 'category')
            serializer = MonthlyRevenueTargetSerializer(queryset, many=True)
            return Response(serializer.data)

        elif request.method == 'POST':
            # Bulk create/update targets
            targets_data = request.data if isinstance(request.data, list) else [request.data]

            created_targets = []
            updated_targets = []

            for target_data in targets_data:
                # Check if target exists
                existing_target = MonthlyRevenueTarget.objects.filter(
                    year=target_data.get('year'),
                    month=target_data.get('month'),
                    category=target_data.get('category'),
                    currency=target_data.get('currency'),
                    billing_entity=target_data.get('billing_entity')
                ).first()

                if existing_target:
                    # Update existing
                    serializer = MonthlyRevenueTargetSerializer(existing_target, data=target_data, partial=True)
                    if serializer.is_valid():
                        serializer.save(created_by=request.user)
                        updated_targets.append(serializer.data)
                    else:
                        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
                else:
                    # Create new
                    serializer = MonthlyRevenueTargetSerializer(data=target_data)
                    if serializer.is_valid():
                        serializer.save(created_by=request.user)
                        created_targets.append(serializer.data)
                    else:
                        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

            return Response({
                'created': created_targets,
                'updated': updated_targets,
                'total': len(created_targets) + len(updated_targets)
            }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='year-over-year')
    def year_over_year(self, request):
        """
        GET /api/v1/revenue/year-over-year/?year=2026&compare_year=2025&currency=USD&billing_entity=bmasia_hk

        Returns year-over-year comparison data for the specified years.
        Shows month-by-month comparison of revenue categories.

        Response format:
        {
            "year": 2026,
            "compare_year": 2025,
            "currency": "USD",
            "billing_entity": "bmasia_hk",
            "comparison": [
                {
                    "month": 1,
                    "current_year": {"new": 50000, "renewal": 100000, "addon": 10000, "churn": -20000, "total": 140000},
                    "previous_year": {"new": 40000, "renewal": 90000, "addon": 8000, "churn": -15000, "total": 123000},
                    "growth": {"new": 25.0, "renewal": 11.1, "addon": 25.0, "churn": -33.3, "total": 13.8}
                },
                ...
            ]
        }
        """
        year = request.query_params.get('year', business_today().year)
        compare_year = request.query_params.get('compare_year', int(year) - 1 if year else business_today().year - 1)
        currency = request.query_params.get('currency', 'USD')
        billing_entity = request.query_params.get('billing_entity', 'bmasia_hk')

        try:
            year = int(year)
            compare_year = int(compare_year)
        except ValueError:
            return Response(
                {"error": "Invalid year parameters"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get snapshots for both years
        current_snapshots = MonthlyRevenueSnapshot.objects.filter(
            year=year,
            currency=currency,
            billing_entity=billing_entity
        ).order_by('month', 'category')

        previous_snapshots = MonthlyRevenueSnapshot.objects.filter(
            year=compare_year,
            currency=currency,
            billing_entity=billing_entity
        ).order_by('month', 'category')

        # Aggregate by month and category
        def aggregate_snapshots(snapshots):
            data = {}
            for snapshot in snapshots:
                month = snapshot.month
                if month not in data:
                    data[month] = {'new': 0, 'renewal': 0, 'addon': 0, 'churn': 0}
                data[month][snapshot.category] = float(snapshot.contracted_value)
            return data

        current_data = aggregate_snapshots(current_snapshots)
        previous_data = aggregate_snapshots(previous_snapshots)

        # Calculate comparison
        comparison = []
        for month in range(1, 13):
            current = current_data.get(month, {'new': 0, 'renewal': 0, 'addon': 0, 'churn': 0})
            previous = previous_data.get(month, {'new': 0, 'renewal': 0, 'addon': 0, 'churn': 0})

            current_total = current['new'] + current['renewal'] + current['addon'] + current['churn']
            previous_total = previous['new'] + previous['renewal'] + previous['addon'] + previous['churn']

            # Calculate growth percentages
            growth = {}
            for category in ['new', 'renewal', 'addon', 'churn']:
                if previous[category] != 0:
                    growth[category] = round(((current[category] - previous[category]) / abs(previous[category])) * 100, 1)
                else:
                    growth[category] = 0 if current[category] == 0 else 100.0

            if previous_total != 0:
                growth['total'] = round(((current_total - previous_total) / abs(previous_total)) * 100, 1)
            else:
                growth['total'] = 0 if current_total == 0 else 100.0

            comparison.append({
                'month': month,
                'current_year': {**current, 'total': current_total},
                'previous_year': {**previous, 'total': previous_total},
                'growth': growth
            })

        return Response({
            'year': year,
            'compare_year': compare_year,
            'currency': currency,
            'billing_entity': billing_entity,
            'comparison': comparison
        })

    @action(detail=False, methods=['get'], url_path='events')
    def events(self, request):
        """
        GET /api/v1/revenue/events/?contract={contract_id}&event_type={type}&start_date={date}&end_date={date}

        Returns list of contract revenue events with filtering options.
        """
        queryset = ContractRevenueEvent.objects.select_related('contract', 'contract__company', 'created_by').all()

        # Apply filters
        contract_id = request.query_params.get('contract')
        if contract_id:
            queryset = queryset.filter(contract_id=contract_id)

        event_type = request.query_params.get('event_type')
        if event_type:
            queryset = queryset.filter(event_type=event_type)

        start_date = request.query_params.get('start_date')
        if start_date:
            queryset = queryset.filter(event_date__gte=start_date)

        end_date = request.query_params.get('end_date')
        if end_date:
            queryset = queryset.filter(event_date__lte=end_date)

        queryset = queryset.order_by('-event_date', '-created_at')[:100]  # Limit to 100 most recent
        serializer = ContractRevenueEventSerializer(queryset, many=True)
        return Response(serializer.data)

    def list(self, request):
        """
        GET /api/v1/revenue/?year={year}&month={month}&currency={currency}&billing_entity={entity}&category={category}

        Returns list of monthly revenue snapshots with filtering options.
        """
        queryset = MonthlyRevenueSnapshot.objects.all()

        # Apply filters
        year = request.query_params.get('year')
        if year:
            try:
                queryset = queryset.filter(year=int(year))
            except ValueError:
                return Response({"error": "Invalid year parameter"}, status=status.HTTP_400_BAD_REQUEST)

        month = request.query_params.get('month')
        if month:
            try:
                queryset = queryset.filter(month=int(month))
            except ValueError:
                return Response({"error": "Invalid month parameter"}, status=status.HTTP_400_BAD_REQUEST)

        currency = request.query_params.get('currency')
        if currency:
            queryset = queryset.filter(currency=currency)

        billing_entity = request.query_params.get('billing_entity')
        if billing_entity:
            queryset = queryset.filter(billing_entity=billing_entity)

        category = request.query_params.get('category')
        if category:
            queryset = queryset.filter(category=category)

        queryset = queryset.order_by('-year', '-month', 'category')
        serializer = MonthlyRevenueSnapshotSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['post'], url_path='classify-contracts', permission_classes=[FinanceOrAdminOnWebsite])
    def classify_contracts(self, request):
        """
        POST /api/v1/revenue/classify-contracts/

        Classify all contracts by lifecycle type (new/renewal/addon/churn).
        Use this to auto-detect and set lifecycle_type for contracts.

        Body:
        - force: boolean (optional) - If true, reclassify all contracts except manually set ones

        Returns:
        - counts by lifecycle type
        """
        from crm_app.services.revenue_tracking_service import RevenueTrackingService

        force = request.data.get('force', False)

        try:
            service = RevenueTrackingService()
            results = service.classify_all_contracts(force=force)

            return Response({
                'success': True,
                'classified': results,
                'total': sum(results.values()),
                'message': f"Classified {sum(results.values())} contracts"
            })
        except Exception as e:
            return Response({
                'success': False,
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], url_path='generate-snapshots', permission_classes=[FinanceOrAdminOnWebsite])
    def generate_snapshots(self, request):
        """
        POST /api/v1/revenue/generate-snapshots/

        Generate monthly revenue snapshots from contract data.

        Body:
        - year: int (required) - Year to generate snapshots for
        - month: int (optional) - Specific month (1-12), or all months if not provided
        - billing_entity: string (optional) - Filter by entity (bmasia_th or bmasia_hk)
        - currency: string (optional) - Filter by currency (USD, THB)
        - force: boolean (optional) - Recalculate even if manually overridden

        Returns:
        - count of snapshots created/updated
        """
        from crm_app.services.revenue_tracking_service import RevenueTrackingService

        year = request.data.get('year')
        if not year:
            return Response({
                'error': 'year is required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
        except ValueError:
            return Response({
                'error': 'Invalid year parameter'
            }, status=status.HTTP_400_BAD_REQUEST)

        month = request.data.get('month')
        billing_entity = request.data.get('billing_entity')
        currency = request.data.get('currency')
        force = request.data.get('force', False)

        try:
            service = RevenueTrackingService()

            if month:
                try:
                    month = int(month)
                except ValueError:
                    return Response({
                        'error': 'Invalid month parameter'
                    }, status=status.HTTP_400_BAD_REQUEST)

                snapshots = service.generate_monthly_snapshot(
                    year=year,
                    month=month,
                    billing_entity=billing_entity,
                    currency=currency,
                    force=force
                )
            else:
                # Generate for all months
                snapshots = service.generate_snapshots_for_year(year, force=force)

            return Response({
                'success': True,
                'snapshots_created': len(snapshots),
                'year': year,
                'month': month,
                'message': f"Generated {len(snapshots)} snapshots for {year}" + (f"-{month:02d}" if month else "")
            })
        except Exception as e:
            return Response({
                'success': False,
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], url_path='initialize', permission_classes=[FinanceOrAdminOnWebsite])
    def initialize(self, request):
        """
        POST /api/v1/revenue/initialize/

        Initialize the finance module by classifying all contracts and creating events.
        Use this once when first setting up the Finance Module.

        WARNING: This will classify all contracts and create revenue events.
        Only run once per installation.

        Returns:
        - contracts_classified: count
        - events_created: count
        - errors: list of any errors
        """
        from crm_app.services.revenue_tracking_service import RevenueTrackingService

        try:
            service = RevenueTrackingService()
            results = service.initialize_from_existing_contracts(created_by=request.user)

            return Response({
                'success': True,
                'contracts_classified': results['contracts_classified'],
                'events_created': results['events_created'],
                'errors': results['errors'],
                'message': f"Initialized finance module: {results['contracts_classified']} contracts, {results['events_created']} events"
            })
        except Exception as e:
            return Response({
                'success': False,
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ARAgingViewSet(viewsets.ViewSet):
    """
    ViewSet for Accounts Receivable Aging Report.

    Endpoints:
    - GET /api/v1/ar-aging/report/ - Full AR aging report with invoice details
    - GET /api/v1/ar-aging/summary/ - Summary totals by aging bucket
    - GET /api/v1/ar-aging/overdue/ - List of overdue invoices
    - GET /api/v1/ar-aging/collection-priority/ - Prioritized collection list
    """
    # Reads: the finance role. Writes: the finance role and a person signed in to the website.
    permission_classes = [IsAuthenticated, IsFinanceOrAdmin, WritesOnWebsite]

    @action(detail=False, methods=['get'], url_path='report')
    def report(self, request):
        """
        GET /api/v1/ar-aging/report/?currency=USD&billing_entity=bmasia_th&as_of_date=2026-01-13

        Returns full AR aging report with invoice details grouped by company.
        """
        from crm_app.services.ar_aging_service import ARAgingService
        from datetime import datetime

        currency = request.query_params.get('currency')
        billing_entity = request.query_params.get('billing_entity')
        as_of_date_str = request.query_params.get('as_of_date')

        as_of_date = None
        if as_of_date_str:
            try:
                as_of_date = datetime.strptime(as_of_date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response({
                    'error': 'Invalid date format. Use YYYY-MM-DD'
                }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = ARAgingService()
            report = service.get_ar_aging_report(
                as_of_date=as_of_date,
                currency=currency,
                billing_entity=billing_entity
            )
            return Response(report)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='summary')
    def summary(self, request):
        """
        GET /api/v1/ar-aging/summary/?currency=USD&billing_entity=bmasia_th

        Returns just the summary totals (for dashboard KPI cards).
        """
        from crm_app.services.ar_aging_service import ARAgingService

        currency = request.query_params.get('currency')
        billing_entity = request.query_params.get('billing_entity')

        try:
            service = ARAgingService()
            summary = service.get_ar_summary(
                currency=currency,
                billing_entity=billing_entity
            )
            return Response(summary)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='overdue')
    def overdue(self, request):
        """
        GET /api/v1/ar-aging/overdue/?min_days=30&currency=USD&billing_entity=bmasia_th

        Returns list of invoices overdue by at least min_days.
        """
        from crm_app.services.ar_aging_service import ARAgingService

        min_days = request.query_params.get('min_days', 1)
        currency = request.query_params.get('currency')
        billing_entity = request.query_params.get('billing_entity')

        try:
            min_days = int(min_days)
        except ValueError:
            return Response({
                'error': 'Invalid min_days parameter'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = ARAgingService()
            invoices = service.get_overdue_invoices(
                min_days_overdue=min_days,
                currency=currency,
                billing_entity=billing_entity
            )
            return Response({
                'count': len(invoices),
                'min_days_overdue': min_days,
                'invoices': invoices
            })
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='collection-priority')
    def collection_priority(self, request):
        """
        GET /api/v1/ar-aging/collection-priority/?limit=20&currency=USD

        Returns prioritized list for collection efforts.
        Sorted by: amount * days_overdue (highest priority first)
        """
        from crm_app.services.ar_aging_service import ARAgingService

        limit = request.query_params.get('limit', 20)
        currency = request.query_params.get('currency')
        billing_entity = request.query_params.get('billing_entity')

        try:
            limit = int(limit)
        except ValueError:
            limit = 20

        try:
            service = ARAgingService()
            priority_list = service.get_collection_priority_list(
                currency=currency,
                billing_entity=billing_entity,
                limit=limit
            )
            return Response({
                'count': len(priority_list),
                'invoices': priority_list
            })
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# ============================================================================
# EXPENSE MODULE ViewSets (Phase 3 - Finance Module)
# ============================================================================

class VendorViewSet(BaseModelViewSet):
    """
    ViewSet for Vendor management.

    Vendors are suppliers/payees for expense tracking and AP aging.

    Endpoints:
    - GET /api/v1/vendors/ - List all vendors
    - POST /api/v1/vendors/ - Create vendor
    - GET /api/v1/vendors/{id}/ - Get vendor details
    - PUT/PATCH /api/v1/vendors/{id}/ - Update vendor
    - DELETE /api/v1/vendors/{id}/ - Delete vendor
    - GET /api/v1/vendors/active/ - List active vendors only
    - GET /api/v1/vendors/by-entity/?entity=bmasia_th - Filter by billing entity
    """
    queryset = Vendor.objects.all()
    serializer_class = VendorSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['billing_entity', 'is_active', 'default_currency', 'payment_terms']
    search_fields = ['name', 'legal_name', 'contact_name', 'email']
    ordering_fields = ['name', 'created_at', 'updated_at']
    ordering = ['name']

    @action(detail=False, methods=['get'], url_path='active')
    def active(self, request):
        """GET /api/v1/vendors/active/ - List active vendors only"""
        vendors = self.get_queryset().filter(is_active=True)
        serializer = self.get_serializer(vendors, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='by-entity')
    def by_entity(self, request):
        """GET /api/v1/vendors/by-entity/?entity=bmasia_th"""
        entity = request.query_params.get('entity')
        if not entity:
            return Response({'error': 'entity parameter required'}, status=status.HTTP_400_BAD_REQUEST)

        vendors = self.get_queryset().filter(
            Q(billing_entity=entity) | Q(billing_entity='both'),
            is_active=True
        )
        serializer = self.get_serializer(vendors, many=True)
        return Response(serializer.data)


class ExpenseCategoryViewSet(BaseModelViewSet):
    """
    ViewSet for Expense Category management.

    Categories organize expenses for P&L reporting (COGS, G&A, Sales & Marketing, CapEx).

    Endpoints:
    - GET /api/v1/expense-categories/ - List all categories
    - POST /api/v1/expense-categories/ - Create category
    - GET /api/v1/expense-categories/{id}/ - Get category details
    - PUT/PATCH /api/v1/expense-categories/{id}/ - Update category
    - DELETE /api/v1/expense-categories/{id}/ - Delete category
    - GET /api/v1/expense-categories/tree/ - Get hierarchical tree view
    - GET /api/v1/expense-categories/by-type/?type=opex_cogs - Filter by type
    - POST /api/v1/expense-categories/initialize-defaults/ - Create default categories
    """
    queryset = ExpenseCategory.objects.all()
    serializer_class = ExpenseCategorySerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['category_type', 'is_active', 'is_depreciable', 'parent_category']
    search_fields = ['name', 'description']
    ordering_fields = ['category_type', 'sort_order', 'name']
    ordering = ['category_type', 'sort_order', 'name']

    @action(detail=False, methods=['get'], url_path='tree')
    def tree(self, request):
        """
        GET /api/v1/expense-categories/tree/

        Returns hierarchical tree view of categories.
        """
        # Get top-level categories (no parent)
        top_level = self.get_queryset().filter(
            parent_category__isnull=True,
            is_active=True
        ).prefetch_related('subcategories')

        def build_tree(category):
            return {
                'id': str(category.id),
                'name': category.name,
                'category_type': category.category_type,
                'full_path': category.full_path,
                'is_depreciable': category.is_depreciable,
                'children': [build_tree(sub) for sub in category.subcategories.filter(is_active=True)]
            }

        tree = [build_tree(cat) for cat in top_level]
        return Response(tree)

    @action(detail=False, methods=['get'], url_path='by-type')
    def by_type(self, request):
        """GET /api/v1/expense-categories/by-type/?type=opex_cogs"""
        category_type = request.query_params.get('type')
        if not category_type:
            return Response({'error': 'type parameter required'}, status=status.HTTP_400_BAD_REQUEST)

        categories = self.get_queryset().filter(
            category_type=category_type,
            is_active=True
        )
        serializer = self.get_serializer(categories, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['post'], url_path='initialize-defaults', permission_classes=[FinanceOrAdminOnWebsite])
    def initialize_defaults(self, request):
        """
        POST /api/v1/expense-categories/initialize-defaults/

        Creates default expense categories if they don't exist.
        """
        defaults = [
            # COGS Categories
            {'name': 'Soundtrack Licenses', 'category_type': 'opex_cogs', 'sort_order': 10},
            {'name': 'Hardware Costs', 'category_type': 'opex_cogs', 'sort_order': 20},
            {'name': 'Technical Support', 'category_type': 'opex_cogs', 'sort_order': 30},

            # G&A Categories
            {'name': 'Salaries (Non-Sales)', 'category_type': 'opex_gna', 'sort_order': 10},
            {'name': 'Office Rent', 'category_type': 'opex_gna', 'sort_order': 20},
            {'name': 'Utilities', 'category_type': 'opex_gna', 'sort_order': 30},
            {'name': 'Insurance', 'category_type': 'opex_gna', 'sort_order': 40},
            {'name': 'Professional Services', 'category_type': 'opex_gna', 'sort_order': 50},
            {'name': 'Office Supplies', 'category_type': 'opex_gna', 'sort_order': 60},
            {'name': 'Software Subscriptions', 'category_type': 'opex_gna', 'sort_order': 70},

            # Sales & Marketing Categories
            {'name': 'Sales Salaries & Commissions', 'category_type': 'opex_sales', 'sort_order': 10},
            {'name': 'Marketing Campaigns', 'category_type': 'opex_sales', 'sort_order': 20},
            {'name': 'Travel & Entertainment', 'category_type': 'opex_sales', 'sort_order': 30},
            {'name': 'Trade Shows & Events', 'category_type': 'opex_sales', 'sort_order': 40},

            # CapEx Categories
            {'name': 'Computer Equipment', 'category_type': 'capex', 'is_depreciable': True, 'useful_life_months': 36, 'depreciation_rate': 33.33, 'sort_order': 10},
            {'name': 'Office Equipment', 'category_type': 'capex', 'is_depreciable': True, 'useful_life_months': 60, 'depreciation_rate': 20.00, 'sort_order': 20},
            {'name': 'Software Licenses (Multi-Year)', 'category_type': 'capex', 'is_depreciable': True, 'useful_life_months': 36, 'depreciation_rate': 33.33, 'sort_order': 30},
        ]

        created = 0
        for cat_data in defaults:
            obj, was_created = ExpenseCategory.objects.get_or_create(
                name=cat_data['name'],
                defaults=cat_data
            )
            if was_created:
                created += 1

        return Response({
            'success': True,
            'created': created,
            'message': f'Created {created} default categories'
        })


class RecurringExpenseViewSet(BaseModelViewSet):
    """
    ViewSet for Recurring Expense management.

    Recurring expenses are fixed monthly costs that auto-generate ExpenseEntry records.

    Endpoints:
    - GET /api/v1/recurring-expenses/ - List all recurring expenses
    - POST /api/v1/recurring-expenses/ - Create recurring expense
    - GET /api/v1/recurring-expenses/{id}/ - Get details
    - PUT/PATCH /api/v1/recurring-expenses/{id}/ - Update
    - DELETE /api/v1/recurring-expenses/{id}/ - Delete
    - GET /api/v1/recurring-expenses/active/ - List active only
    - POST /api/v1/recurring-expenses/{id}/generate-entries/ - Generate expense entries for a period
    """
    queryset = RecurringExpense.objects.all()
    serializer_class = RecurringExpenseSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['category', 'vendor', 'billing_entity', 'is_active', 'currency']
    search_fields = ['name', 'notes']
    ordering_fields = ['name', 'amount', 'created_at']
    ordering = ['name']

    def get_queryset(self):
        return RecurringExpense.objects.select_related('category', 'vendor').all()

    @action(detail=False, methods=['get'], url_path='active')
    def active(self, request):
        """GET /api/v1/recurring-expenses/active/ - List active recurring expenses"""
        expenses = self.get_queryset().filter(is_active=True)
        serializer = self.get_serializer(expenses, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='generate-entries', permission_classes=[FinanceOrAdminOnWebsite])
    def generate_entries(self, request, pk=None):
        """
        POST /api/v1/recurring-expenses/{id}/generate-entries/

        Body: { "year": 2026, "month": 1 }

        Generates an expense entry for the specified month.
        """
        from datetime import date
        from decimal import Decimal

        recurring = self.get_object()

        year = request.data.get('year')
        month = request.data.get('month')

        if not year or not month:
            return Response({
                'error': 'year and month are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            month = int(month)
        except ValueError:
            return Response({
                'error': 'year and month must be integers'
            }, status=status.HTTP_400_BAD_REQUEST)

        # Check if already generated
        target_date = date(year, month, recurring.payment_day)
        existing = ExpenseEntry.objects.filter(
            recurring_expense=recurring,
            expense_date__year=year,
            expense_date__month=month
        ).exists()

        if existing:
            return Response({
                'error': f'Entry already exists for {year}-{month:02d}'
            }, status=status.HTTP_400_BAD_REQUEST)

        # Check if within start/end date range
        if recurring.start_date > target_date:
            return Response({
                'error': f'Recurring expense starts on {recurring.start_date}'
            }, status=status.HTTP_400_BAD_REQUEST)

        if recurring.end_date and recurring.end_date < target_date:
            return Response({
                'error': f'Recurring expense ended on {recurring.end_date}'
            }, status=status.HTTP_400_BAD_REQUEST)

        # Calculate due date based on vendor payment terms
        due_date = target_date
        if recurring.vendor and recurring.vendor.payment_terms:
            terms_days = {
                'immediate': 0,
                'net_15': 15,
                'net_30': 30,
                'net_45': 45,
                'net_60': 60
            }
            days = terms_days.get(recurring.vendor.payment_terms, 30)
            due_date = target_date + timedelta(days=days)

        # Create expense entry
        entry = ExpenseEntry.objects.create(
            category=recurring.category,
            vendor=recurring.vendor,
            recurring_expense=recurring,
            description=f"{recurring.name} - {year}/{month:02d}",
            amount=recurring.amount,
            currency=recurring.currency,
            billing_entity=recurring.billing_entity,
            expense_date=target_date,
            due_date=due_date,
            status='pending',
            created_by=request.user if request.user.is_authenticated else None
        )

        # Update last_generated_month
        recurring.last_generated_month = target_date
        recurring.save(update_fields=['last_generated_month'])

        return Response({
            'success': True,
            'expense_entry_id': str(entry.id),
            'message': f'Generated expense entry for {year}-{month:02d}'
        })


class ExpenseEntryViewSet(BaseModelViewSet):
    """
    ViewSet for Expense Entry management.

    Individual expense records for tracking AP and generating P&L.

    Endpoints:
    - GET /api/v1/expenses/ - List all expenses
    - POST /api/v1/expenses/ - Create expense
    - GET /api/v1/expenses/{id}/ - Get details
    - PUT/PATCH /api/v1/expenses/{id}/ - Update
    - DELETE /api/v1/expenses/{id}/ - Delete
    - POST /api/v1/expenses/{id}/approve/ - Approve expense
    - POST /api/v1/expenses/{id}/pay/ - Mark as paid
    - POST /api/v1/expenses/{id}/cancel/ - Cancel expense
    - GET /api/v1/expenses/pending/ - List pending expenses
    - GET /api/v1/expenses/by-month/?year=2026&month=1 - Expenses for a month
    """
    queryset = ExpenseEntry.objects.all()
    serializer_class = ExpenseEntrySerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['category', 'vendor', 'billing_entity', 'status', 'currency']
    search_fields = ['description', 'vendor_invoice_number', 'notes']
    ordering_fields = ['expense_date', 'due_date', 'amount', 'created_at']
    ordering = ['-expense_date', '-created_at']

    def get_queryset(self):
        return ExpenseEntry.objects.select_related('category', 'vendor', 'recurring_expense', 'created_by', 'approved_by').all()

    def get_serializer_class(self):
        if self.action == 'create':
            return ExpenseEntryCreateSerializer
        return ExpenseEntrySerializer

    @action(detail=True, methods=['post'], url_path='approve', permission_classes=[FinanceOrAdminOnWebsite])
    def approve(self, request, pk=None):
        """POST /api/v1/expenses/{id}/approve/ - Approve expense"""
        expense = self.get_object()

        if expense.status not in ['draft', 'pending']:
            return Response({
                'error': f'Cannot approve expense with status: {expense.status}'
            }, status=status.HTTP_400_BAD_REQUEST)

        expense.status = 'approved'
        expense.approved_by = request.user if request.user.is_authenticated else None
        expense.approved_at = timezone.now()
        expense.save(update_fields=['status', 'approved_by', 'approved_at', 'updated_at'])

        serializer = self.get_serializer(expense)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='pay', permission_classes=[FinanceOrAdminOnWebsite])
    def pay(self, request, pk=None):
        """
        POST /api/v1/expenses/{id}/pay/

        Body: {
            "payment_date": "2026-01-15",
            "payment_method": "bank_transfer",
            "payment_reference": "REF-12345"
        }
        """
        from datetime import datetime

        expense = self.get_object()

        if expense.status not in ['pending', 'approved']:
            return Response({
                'error': f'Cannot pay expense with status: {expense.status}'
            }, status=status.HTTP_400_BAD_REQUEST)

        payment_date_str = request.data.get('payment_date')
        if payment_date_str:
            try:
                payment_date = datetime.strptime(payment_date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response({
                    'error': 'Invalid payment_date format. Use YYYY-MM-DD'
                }, status=status.HTTP_400_BAD_REQUEST)
        else:
            payment_date = business_today()

        expense.status = 'paid'
        expense.payment_date = payment_date
        expense.payment_method = request.data.get('payment_method', '')
        expense.payment_reference = request.data.get('payment_reference', '')
        expense.save(update_fields=['status', 'payment_date', 'payment_method', 'payment_reference', 'updated_at'])

        serializer = self.get_serializer(expense)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='cancel', permission_classes=[FinanceOrAdminOnWebsite])
    def cancel(self, request, pk=None):
        """POST /api/v1/expenses/{id}/cancel/ - Cancel expense"""
        expense = self.get_object()

        if expense.status == 'paid':
            return Response({
                'error': 'Cannot cancel a paid expense'
            }, status=status.HTTP_400_BAD_REQUEST)

        expense.status = 'cancelled'
        expense.save(update_fields=['status', 'updated_at'])

        serializer = self.get_serializer(expense)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='pending')
    def pending(self, request):
        """GET /api/v1/expenses/pending/ - List pending expenses"""
        expenses = self.get_queryset().filter(status='pending')
        serializer = self.get_serializer(expenses, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='by-month')
    def by_month(self, request):
        """
        GET /api/v1/expenses/by-month/?year=2026&month=1&currency=THB&billing_entity=bmasia_th

        Returns expenses for a specific month (for P&L calculation).
        """
        year = request.query_params.get('year')
        month = request.query_params.get('month')
        currency = request.query_params.get('currency')
        billing_entity = request.query_params.get('billing_entity')

        if not year or not month:
            return Response({
                'error': 'year and month are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            month = int(month)
        except ValueError:
            return Response({
                'error': 'year and month must be integers'
            }, status=status.HTTP_400_BAD_REQUEST)

        queryset = self.get_queryset().filter(
            expense_date__year=year,
            expense_date__month=month,
            status__in=['approved', 'paid']
        )

        if currency:
            queryset = queryset.filter(currency=currency)
        if billing_entity:
            queryset = queryset.filter(billing_entity=billing_entity)

        serializer = self.get_serializer(queryset, many=True)
        return Response({
            'year': year,
            'month': month,
            'count': queryset.count(),
            'expenses': serializer.data
        })


class APAgingViewSet(viewsets.ViewSet):
    """
    ViewSet for Accounts Payable Aging Report.

    Endpoints:
    - GET /api/v1/ap-aging/report/ - Full AP aging report with expense details
    - GET /api/v1/ap-aging/summary/ - Summary totals by aging bucket
    - GET /api/v1/ap-aging/overdue/ - List of overdue expenses
    - GET /api/v1/ap-aging/payment-priority/ - Prioritized payment list
    - GET /api/v1/ap-aging/monthly-summary/?year=2026&month=1 - Monthly expense summary (for P&L)
    """
    # Reads: the finance role. Writes: the finance role and a person signed in to the website.
    permission_classes = [IsAuthenticated, IsFinanceOrAdmin, WritesOnWebsite]

    @action(detail=False, methods=['get'], url_path='report')
    def report(self, request):
        """
        GET /api/v1/ap-aging/report/?currency=THB&billing_entity=bmasia_th&as_of_date=2026-01-13

        Returns full AP aging report with expense details grouped by vendor.
        """
        from crm_app.services.ap_aging_service import APAgingService
        from datetime import datetime

        currency = request.query_params.get('currency')
        billing_entity = request.query_params.get('billing_entity')
        as_of_date_str = request.query_params.get('as_of_date')

        as_of_date = None
        if as_of_date_str:
            try:
                as_of_date = datetime.strptime(as_of_date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response({
                    'error': 'Invalid date format. Use YYYY-MM-DD'
                }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = APAgingService()
            report = service.get_ap_aging_report(
                as_of_date=as_of_date,
                currency=currency,
                billing_entity=billing_entity
            )
            return Response(report)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='summary')
    def summary(self, request):
        """
        GET /api/v1/ap-aging/summary/?currency=THB&billing_entity=bmasia_th

        Returns just the summary totals (for dashboard KPI cards).
        """
        from crm_app.services.ap_aging_service import APAgingService

        currency = request.query_params.get('currency')
        billing_entity = request.query_params.get('billing_entity')

        try:
            service = APAgingService()
            summary = service.get_ap_summary(
                currency=currency,
                billing_entity=billing_entity
            )
            return Response(summary)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='overdue')
    def overdue(self, request):
        """
        GET /api/v1/ap-aging/overdue/?min_days=30&currency=THB&billing_entity=bmasia_th

        Returns list of expenses overdue by at least min_days.
        """
        from crm_app.services.ap_aging_service import APAgingService

        min_days = request.query_params.get('min_days', 1)
        currency = request.query_params.get('currency')
        billing_entity = request.query_params.get('billing_entity')

        try:
            min_days = int(min_days)
        except ValueError:
            return Response({
                'error': 'Invalid min_days parameter'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = APAgingService()
            expenses = service.get_overdue_expenses(
                min_days_overdue=min_days,
                currency=currency,
                billing_entity=billing_entity
            )
            return Response({
                'count': len(expenses),
                'min_days_overdue': min_days,
                'expenses': expenses
            })
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='payment-priority')
    def payment_priority(self, request):
        """
        GET /api/v1/ap-aging/payment-priority/?limit=20&currency=THB

        Returns prioritized list for payment.
        Sorted by: amount * days_overdue (highest priority first)
        """
        from crm_app.services.ap_aging_service import APAgingService

        limit = request.query_params.get('limit', 20)
        currency = request.query_params.get('currency')
        billing_entity = request.query_params.get('billing_entity')

        try:
            limit = int(limit)
        except ValueError:
            limit = 20

        try:
            service = APAgingService()
            priority_list = service.get_payment_priority_list(
                currency=currency,
                billing_entity=billing_entity,
                limit=limit
            )
            return Response({
                'count': len(priority_list),
                'expenses': priority_list
            })
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='monthly-summary')
    def monthly_summary(self, request):
        """
        GET /api/v1/ap-aging/monthly-summary/?year=2026&month=1&currency=THB&billing_entity=bmasia_th

        Returns expense summary by category type for P&L generation.
        """
        from crm_app.services.ap_aging_service import APAgingService

        year = request.query_params.get('year')
        month = request.query_params.get('month')
        currency = request.query_params.get('currency')
        billing_entity = request.query_params.get('billing_entity')

        if not year:
            return Response({
                'error': 'year is required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            month = int(month) if month else None
        except ValueError:
            return Response({
                'error': 'year and month must be integers'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = APAgingService()
            summary = service.get_monthly_expense_summary(
                year=year,
                month=month,
                currency=currency,
                billing_entity=billing_entity
            )
            return Response(summary)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ProfitLossViewSet(viewsets.ViewSet):
    """
    ViewSet for Profit & Loss Statement generation.

    Endpoints:
    - GET /api/v1/profit-loss/monthly/?year=2026&month=1 - Monthly P&L statement
    - GET /api/v1/profit-loss/ytd/?year=2026&through_month=6 - Year-to-date P&L
    - GET /api/v1/profit-loss/comparative/?year=2026&month=1&compare_year=2025 - YoY comparison
    - GET /api/v1/profit-loss/trend/?year=2026 - Monthly trend data
    """
    # Reads: the finance role. Writes: the finance role and a person signed in to the website.
    permission_classes = [IsAuthenticated, IsFinanceOrAdmin, WritesOnWebsite]

    @action(detail=False, methods=['get'], url_path='monthly')
    def monthly(self, request):
        """
        GET /api/v1/profit-loss/monthly/?year=2026&month=1&billing_entity=bmasia_th&currency=THB

        Returns P&L statement for a single month.
        """
        from crm_app.services.profit_loss_service import ProfitLossService

        year = request.query_params.get('year')
        month = request.query_params.get('month')
        billing_entity = request.query_params.get('billing_entity')
        currency = request.query_params.get('currency')

        if not year or not month:
            return Response({
                'error': 'year and month are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            month = int(month)
        except ValueError:
            return Response({
                'error': 'year and month must be integers'
            }, status=status.HTTP_400_BAD_REQUEST)

        if month < 1 or month > 12:
            return Response({
                'error': 'month must be between 1 and 12'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = ProfitLossService()
            pl = service.get_monthly_profit_loss(
                year=year,
                month=month,
                billing_entity=billing_entity,
                currency=currency
            )
            return Response(pl)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='ytd')
    def ytd(self, request):
        """
        GET /api/v1/profit-loss/ytd/?year=2026&through_month=6&billing_entity=bmasia_th&currency=THB

        Returns Year-to-Date P&L statement.
        """
        from crm_app.services.profit_loss_service import ProfitLossService

        year = request.query_params.get('year')
        through_month = request.query_params.get('through_month')
        billing_entity = request.query_params.get('billing_entity')
        currency = request.query_params.get('currency')

        if not year or not through_month:
            return Response({
                'error': 'year and through_month are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            through_month = int(through_month)
        except ValueError:
            return Response({
                'error': 'year and through_month must be integers'
            }, status=status.HTTP_400_BAD_REQUEST)

        if through_month < 1 or through_month > 12:
            return Response({
                'error': 'through_month must be between 1 and 12'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = ProfitLossService()
            pl = service.get_ytd_profit_loss(
                year=year,
                through_month=through_month,
                billing_entity=billing_entity,
                currency=currency
            )
            return Response(pl)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='comparative')
    def comparative(self, request):
        """
        GET /api/v1/profit-loss/comparative/?year=2026&month=1&compare_year=2025

        Returns P&L comparison between two periods (Year-over-Year).
        """
        from crm_app.services.profit_loss_service import ProfitLossService

        year = request.query_params.get('year')
        month = request.query_params.get('month')
        compare_year = request.query_params.get('compare_year')
        billing_entity = request.query_params.get('billing_entity')
        currency = request.query_params.get('currency')

        if not year or not month or not compare_year:
            return Response({
                'error': 'year, month, and compare_year are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            month = int(month)
            compare_year = int(compare_year)
        except ValueError:
            return Response({
                'error': 'year, month, and compare_year must be integers'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = ProfitLossService()
            comparison = service.get_comparative_profit_loss(
                year=year,
                month=month,
                compare_year=compare_year,
                billing_entity=billing_entity,
                currency=currency
            )
            return Response(comparison)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='trend')
    def trend(self, request):
        """
        GET /api/v1/profit-loss/trend/?year=2026&billing_entity=bmasia_th&currency=THB

        Returns monthly P&L trend data for charts.
        """
        from crm_app.services.profit_loss_service import ProfitLossService

        year = request.query_params.get('year')
        billing_entity = request.query_params.get('billing_entity')
        currency = request.query_params.get('currency')

        if not year:
            return Response({
                'error': 'year is required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
        except ValueError:
            return Response({
                'error': 'year must be an integer'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = ProfitLossService()
            trend = service.get_monthly_trend(
                year=year,
                billing_entity=billing_entity,
                currency=currency
            )
            return Response({
                'year': year,
                'billing_entity': billing_entity or 'all',
                'currency': currency or 'all',
                'months': trend
            })
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='export/pdf', permission_classes=[FinanceOrAdminOnWebsite])
    def export_pdf(self, request):
        """
        GET /api/v1/profit-loss/export/pdf/?year=2026&month=1&billing_entity=bmasia_th&currency=THB

        Export P&L statement as PDF.
        """
        from crm_app.services.profit_loss_service import ProfitLossService
        from crm_app.services.finance_export_service import FinanceExportService

        year = request.query_params.get('year')
        month = request.query_params.get('month')
        through_month = request.query_params.get('through_month')
        billing_entity = request.query_params.get('billing_entity', 'all')
        currency = request.query_params.get('currency', 'all')

        if not year:
            return Response({'error': 'year is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            if month:
                month = int(month)
            if through_month:
                through_month = int(through_month)
        except ValueError:
            return Response({'error': 'Invalid numeric parameters'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            pl_service = ProfitLossService()
            export_service = FinanceExportService()

            # Get P&L data
            if through_month:
                data = pl_service.get_ytd_profit_loss(year, through_month, billing_entity, currency)
                filename = f"PL_YTD_{year}_through_{through_month}.pdf"
            elif month:
                data = pl_service.get_monthly_profit_loss(year, month, billing_entity, currency)
                filename = f"PL_{year}_{month:02d}.pdf"
            else:
                return Response({'error': 'Either month or through_month is required'}, status=status.HTTP_400_BAD_REQUEST)

            # Generate PDF
            pdf_buffer = export_service.generate_pl_pdf(data, year, month or through_month, billing_entity, currency)

            response = HttpResponse(pdf_buffer.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response

        except Exception as e:
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='export/excel', permission_classes=[FinanceOrAdminOnWebsite])
    def export_excel(self, request):
        """
        GET /api/v1/profit-loss/export/excel/?year=2026&month=1&billing_entity=bmasia_th&currency=THB

        Export P&L statement as Excel.
        """
        from crm_app.services.profit_loss_service import ProfitLossService
        from crm_app.services.finance_export_service import FinanceExportService

        year = request.query_params.get('year')
        month = request.query_params.get('month')
        through_month = request.query_params.get('through_month')
        billing_entity = request.query_params.get('billing_entity', 'all')
        currency = request.query_params.get('currency', 'all')

        if not year:
            return Response({'error': 'year is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            if month:
                month = int(month)
            if through_month:
                through_month = int(through_month)
        except ValueError:
            return Response({'error': 'Invalid numeric parameters'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            pl_service = ProfitLossService()
            export_service = FinanceExportService()

            # Get P&L data
            if through_month:
                data = pl_service.get_ytd_profit_loss(year, through_month, billing_entity, currency)
                filename = f"PL_YTD_{year}_through_{through_month}.xlsx"
            elif month:
                data = pl_service.get_monthly_profit_loss(year, month, billing_entity, currency)
                filename = f"PL_{year}_{month:02d}.xlsx"
            else:
                return Response({'error': 'Either month or through_month is required'}, status=status.HTTP_400_BAD_REQUEST)

            # Generate Excel
            excel_buffer = export_service.generate_pl_excel(data, year, month or through_month, billing_entity, currency)

            response = HttpResponse(
                excel_buffer.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response

        except Exception as e:
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class CashFlowViewSet(viewsets.ViewSet):
    """
    ViewSet for Cash Flow Statement generation.
    Part of Finance Module - Phase 5.

    Endpoints:
    - GET /api/v1/cash-flow/monthly/?year=2026&month=1 - Monthly Cash Flow statement
    - GET /api/v1/cash-flow/ytd/?year=2026&through_month=6 - Year-to-date Cash Flow
    - GET /api/v1/cash-flow/trend/?year=2026 - Monthly trend data
    """
    # Reads: the finance role. Writes: the finance role and a person signed in to the website.
    permission_classes = [IsAuthenticated, IsFinanceOrAdmin, WritesOnWebsite]

    @action(detail=False, methods=['get'], url_path='monthly')
    def monthly(self, request):
        """
        GET /api/v1/cash-flow/monthly/?year=2026&month=1&billing_entity=bmasia_th&currency=THB

        Returns Cash Flow Statement for a single month.
        """
        from crm_app.services.cash_flow_service import CashFlowService

        year = request.query_params.get('year')
        month = request.query_params.get('month')
        billing_entity = request.query_params.get('billing_entity')
        currency = request.query_params.get('currency')

        if not year or not month:
            return Response({
                'error': 'year and month are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            month = int(month)
        except ValueError:
            return Response({
                'error': 'year and month must be integers'
            }, status=status.HTTP_400_BAD_REQUEST)

        if month < 1 or month > 12:
            return Response({
                'error': 'month must be between 1 and 12'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = CashFlowService()
            cf = service.get_monthly_cash_flow(
                year=year,
                month=month,
                billing_entity=billing_entity,
                currency=currency
            )
            return Response(cf)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='ytd')
    def ytd(self, request):
        """
        GET /api/v1/cash-flow/ytd/?year=2026&through_month=6&billing_entity=bmasia_th&currency=THB

        Returns Year-to-Date Cash Flow Statement.
        """
        from crm_app.services.cash_flow_service import CashFlowService

        year = request.query_params.get('year')
        through_month = request.query_params.get('through_month')
        billing_entity = request.query_params.get('billing_entity')
        currency = request.query_params.get('currency')

        if not year or not through_month:
            return Response({
                'error': 'year and through_month are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            through_month = int(through_month)
        except ValueError:
            return Response({
                'error': 'year and through_month must be integers'
            }, status=status.HTTP_400_BAD_REQUEST)

        if through_month < 1 or through_month > 12:
            return Response({
                'error': 'through_month must be between 1 and 12'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = CashFlowService()
            cf = service.get_ytd_cash_flow(
                year=year,
                through_month=through_month,
                billing_entity=billing_entity,
                currency=currency
            )
            return Response(cf)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='trend')
    def trend(self, request):
        """
        GET /api/v1/cash-flow/trend/?year=2026&billing_entity=bmasia_th&currency=THB

        Returns monthly Cash Flow trend data for charts.
        """
        from crm_app.services.cash_flow_service import CashFlowService

        year = request.query_params.get('year')
        billing_entity = request.query_params.get('billing_entity')
        currency = request.query_params.get('currency')

        if not year:
            return Response({
                'error': 'year is required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
        except ValueError:
            return Response({
                'error': 'year must be an integer'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = CashFlowService()
            trend = service.get_monthly_trend(
                year=year,
                billing_entity=billing_entity,
                currency=currency
            )
            return Response(trend)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='export/pdf', permission_classes=[FinanceOrAdminOnWebsite])
    def export_pdf(self, request):
        """
        GET /api/v1/cash-flow/export/pdf/?year=2026&month=1&billing_entity=bmasia_th&currency=THB

        Export Cash Flow statement as PDF.
        """
        from crm_app.services.cash_flow_service import CashFlowService
        from crm_app.services.finance_export_service import FinanceExportService

        year = request.query_params.get('year')
        month = request.query_params.get('month')
        through_month = request.query_params.get('through_month')
        billing_entity = request.query_params.get('billing_entity', 'all')
        currency = request.query_params.get('currency', 'all')

        if not year:
            return Response({'error': 'year is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            if month:
                month = int(month)
            if through_month:
                through_month = int(through_month)
        except ValueError:
            return Response({'error': 'Invalid numeric parameters'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            cf_service = CashFlowService()
            export_service = FinanceExportService()

            # Get Cash Flow data
            if through_month:
                data = cf_service.get_ytd_cash_flow(year, through_month, billing_entity, currency)
                filename = f"CashFlow_YTD_{year}_through_{through_month}.pdf"
            elif month:
                data = cf_service.get_monthly_cash_flow(year, month, billing_entity, currency)
                filename = f"CashFlow_{year}_{month:02d}.pdf"
            else:
                return Response({'error': 'Either month or through_month is required'}, status=status.HTTP_400_BAD_REQUEST)

            # Generate PDF
            pdf_buffer = export_service.generate_cash_flow_pdf(data, year, month or through_month, billing_entity, currency)

            response = HttpResponse(pdf_buffer.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response

        except Exception as e:
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='export/excel', permission_classes=[FinanceOrAdminOnWebsite])
    def export_excel(self, request):
        """
        GET /api/v1/cash-flow/export/excel/?year=2026&month=1&billing_entity=bmasia_th&currency=THB

        Export Cash Flow statement as Excel.
        """
        from crm_app.services.cash_flow_service import CashFlowService
        from crm_app.services.finance_export_service import FinanceExportService

        year = request.query_params.get('year')
        month = request.query_params.get('month')
        through_month = request.query_params.get('through_month')
        billing_entity = request.query_params.get('billing_entity', 'all')
        currency = request.query_params.get('currency', 'all')

        if not year:
            return Response({'error': 'year is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            if month:
                month = int(month)
            if through_month:
                through_month = int(through_month)
        except ValueError:
            return Response({'error': 'Invalid numeric parameters'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            cf_service = CashFlowService()
            export_service = FinanceExportService()

            # Get Cash Flow data
            if through_month:
                data = cf_service.get_ytd_cash_flow(year, through_month, billing_entity, currency)
                filename = f"CashFlow_YTD_{year}_through_{through_month}.xlsx"
            elif month:
                data = cf_service.get_monthly_cash_flow(year, month, billing_entity, currency)
                filename = f"CashFlow_{year}_{month:02d}.xlsx"
            else:
                return Response({'error': 'Either month or through_month is required'}, status=status.HTTP_400_BAD_REQUEST)

            # Generate Excel
            excel_buffer = export_service.generate_cash_flow_excel(data, year, month or through_month, billing_entity, currency)

            response = HttpResponse(
                excel_buffer.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response

        except Exception as e:
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class BalanceSheetViewSet(viewsets.ViewSet):
    """
    ViewSet for Balance Sheet generation.
    Part of Finance Module - Phase 6.

    Endpoints:
    - GET /api/v1/balance-sheet/quarterly/?year=2026&quarter=1 - Quarterly Balance Sheet
    - GET /api/v1/balance-sheet/trend/?year=2026 - Quarterly trend data
    """
    # Reads: the finance role. Writes: the finance role and a person signed in to the website.
    permission_classes = [IsAuthenticated, IsFinanceOrAdmin, WritesOnWebsite]

    @action(detail=False, methods=['get'], url_path='quarterly')
    def quarterly(self, request):
        """
        GET /api/v1/balance-sheet/quarterly/?year=2026&quarter=1&billing_entity=bmasia_th&currency=THB

        Returns Balance Sheet for a specific quarter.
        """
        from crm_app.services.balance_sheet_service import BalanceSheetService

        year = request.query_params.get('year')
        quarter = request.query_params.get('quarter')
        billing_entity = request.query_params.get('billing_entity')
        currency = request.query_params.get('currency')

        if not year or not quarter:
            return Response({
                'error': 'year and quarter are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            quarter = int(quarter)
        except ValueError:
            return Response({
                'error': 'year and quarter must be integers'
            }, status=status.HTTP_400_BAD_REQUEST)

        if quarter < 1 or quarter > 4:
            return Response({
                'error': 'quarter must be between 1 and 4'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = BalanceSheetService()
            bs = service.get_quarterly_balance_sheet(
                year=year,
                quarter=quarter,
                billing_entity=billing_entity,
                currency=currency
            )
            return Response(bs)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='trend')
    def trend(self, request):
        """
        GET /api/v1/balance-sheet/trend/?year=2026&billing_entity=bmasia_th&currency=THB

        Returns quarterly Balance Sheet trend data for charts.
        """
        from crm_app.services.balance_sheet_service import BalanceSheetService

        year = request.query_params.get('year')
        billing_entity = request.query_params.get('billing_entity')
        currency = request.query_params.get('currency')

        if not year:
            return Response({
                'error': 'year is required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
        except ValueError:
            return Response({
                'error': 'year must be an integer'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = BalanceSheetService()
            trend = service.get_quarterly_trend(
                year=year,
                billing_entity=billing_entity,
                currency=currency
            )
            return Response(trend)
        except Exception as e:
            return Response({
                'error': internal_error_text(request, e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='export/pdf', permission_classes=[FinanceOrAdminOnWebsite])
    def export_pdf(self, request):
        """
        GET /api/v1/balance-sheet/export/pdf/?year=2026&quarter=1&billing_entity=bmasia_th&currency=THB

        Export Balance Sheet as PDF.
        """
        from crm_app.services.balance_sheet_service import BalanceSheetService
        from crm_app.services.finance_export_service import FinanceExportService

        year = request.query_params.get('year')
        quarter = request.query_params.get('quarter')
        billing_entity = request.query_params.get('billing_entity', 'all')
        currency = request.query_params.get('currency', 'all')

        if not year or not quarter:
            return Response({'error': 'year and quarter are required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            quarter = int(quarter)
        except ValueError:
            return Response({'error': 'year and quarter must be integers'}, status=status.HTTP_400_BAD_REQUEST)

        if quarter < 1 or quarter > 4:
            return Response({'error': 'quarter must be between 1 and 4'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            bs_service = BalanceSheetService()
            export_service = FinanceExportService()

            # Get Balance Sheet data
            data = bs_service.get_quarterly_balance_sheet(year, quarter, billing_entity, currency)
            filename = f"BalanceSheet_{year}_Q{quarter}.pdf"

            # Generate PDF
            pdf_buffer = export_service.generate_balance_sheet_pdf(data, year, quarter, billing_entity, currency)

            response = HttpResponse(pdf_buffer.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response

        except Exception as e:
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='export/excel', permission_classes=[FinanceOrAdminOnWebsite])
    def export_excel(self, request):
        """
        GET /api/v1/balance-sheet/export/excel/?year=2026&quarter=1&billing_entity=bmasia_th&currency=THB

        Export Balance Sheet as Excel.
        """
        from crm_app.services.balance_sheet_service import BalanceSheetService
        from crm_app.services.finance_export_service import FinanceExportService

        year = request.query_params.get('year')
        quarter = request.query_params.get('quarter')
        billing_entity = request.query_params.get('billing_entity', 'all')
        currency = request.query_params.get('currency', 'all')

        if not year or not quarter:
            return Response({'error': 'year and quarter are required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            quarter = int(quarter)
        except ValueError:
            return Response({'error': 'year and quarter must be integers'}, status=status.HTTP_400_BAD_REQUEST)

        if quarter < 1 or quarter > 4:
            return Response({'error': 'quarter must be between 1 and 4'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            bs_service = BalanceSheetService()
            export_service = FinanceExportService()

            # Get Balance Sheet data
            data = bs_service.get_quarterly_balance_sheet(year, quarter, billing_entity, currency)
            filename = f"BalanceSheet_{year}_Q{quarter}.xlsx"

            # Generate Excel
            excel_buffer = export_service.generate_balance_sheet_excel(data, year, quarter, billing_entity, currency)

            response = HttpResponse(
                excel_buffer.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response

        except Exception as e:
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class RevenueRecognitionViewSet(viewsets.ViewSet):
    """
    ViewSet for Revenue Recognition / Revenue Accrual module.

    Endpoints:
    - GET  /api/v1/revenue-recognition/summary/       - Quarterly summary (Pom's format)
    - GET  /api/v1/revenue-recognition/schedules/      - List schedules with entries
    - GET  /api/v1/revenue-recognition/schedules/{id}/ - Single schedule detail
    - POST /api/v1/revenue-recognition/import/         - Upload Pom's Excel
    - POST /api/v1/revenue-recognition/generate/       - Auto-generate from CRM invoices
    - POST /api/v1/revenue-recognition/regenerate/     - Recalculate all entries
    - PATCH /api/v1/revenue-recognition/schedules/{id}/ - Modify schedule
    - POST /api/v1/revenue-recognition/schedules/{id}/cancel/ - Cancel schedule
    - GET  /api/v1/revenue-recognition/deferred-revenue/ - Balance for B/S
    - GET  /api/v1/revenue-recognition/export/excel/   - Export in Pom's format
    """
    # Reads: the finance role. Writes: the finance role and a person signed in to the website.
    permission_classes = [IsAuthenticated, IsFinanceOrAdmin, WritesOnWebsite]

    @action(detail=False, methods=['get'], url_path='summary')
    def summary(self, request):
        """GET quarterly summary with KPIs and per-product breakdown."""
        from crm_app.services.revenue_recognition_service import RevenueRecognitionService

        year = request.query_params.get('year')
        billing_entity = request.query_params.get('billing_entity')

        if not year or not billing_entity:
            return Response({'error': 'year and billing_entity are required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
        except ValueError:
            return Response({'error': 'year must be an integer'}, status=status.HTTP_400_BAD_REQUEST)

        product = request.query_params.get('product')
        currency = request.query_params.get('currency')

        try:
            service = RevenueRecognitionService()
            data = service.get_quarterly_summary(year, billing_entity, product, currency)
            return Response(data)
        except Exception as e:
            logger.exception("Revenue recognition summary error")
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='schedules')
    def schedules(self, request):
        """GET detailed schedule list with quarterly entries."""
        from crm_app.services.revenue_recognition_service import RevenueRecognitionService

        year = request.query_params.get('year')
        billing_entity = request.query_params.get('billing_entity')

        if not year or not billing_entity:
            return Response({'error': 'year and billing_entity are required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
        except ValueError:
            return Response({'error': 'year must be an integer'}, status=status.HTTP_400_BAD_REQUEST)

        product = request.query_params.get('product')
        currency = request.query_params.get('currency')
        sched_status = request.query_params.get('status', 'active')

        try:
            service = RevenueRecognitionService()
            rows = service.get_schedules_detail(year, billing_entity, product, currency, sched_status)
            return Response(rows)
        except Exception as e:
            logger.exception("Revenue recognition schedules error")
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path=r'schedules/(?P<pk>\d+)')
    def schedule_detail(self, request, pk=None):
        """GET single schedule with all entries."""
        try:
            schedule = RevenueRecognitionSchedule.objects.prefetch_related('entries').get(pk=pk)
        except RevenueRecognitionSchedule.DoesNotExist:
            return Response({'error': 'Schedule not found'}, status=status.HTTP_404_NOT_FOUND)

        entries = []
        for e in schedule.entries.all():
            entries.append({
                'year': e.year,
                'quarter': e.quarter,
                'recognized_amount': float(e.recognized_amount),
                'balance': float(e.balance),
                'is_manually_overridden': e.is_manually_overridden,
                'override_reason': e.override_reason,
            })

        data = {
            'id': schedule.id,
            'invoice_number': schedule.invoice_number,
            'invoice_date': schedule.invoice_date.isoformat(),
            'client_name': schedule.client_name,
            'memo': schedule.memo,
            'billing_entity': schedule.billing_entity,
            'currency': schedule.currency,
            'product': schedule.product,
            'revenue_class': schedule.revenue_class,
            'amount': float(schedule.amount),
            'quantity': float(schedule.quantity),
            'sales_price': float(schedule.sales_price) if schedule.sales_price else None,
            'service_period_start': schedule.service_period_start.isoformat(),
            'service_period_end': schedule.service_period_end.isoformat(),
            'duration_months': float(schedule.duration_months),
            'status': schedule.status,
            'is_imported': schedule.is_imported,
            'entries': entries,
        }
        return Response(data)

    @action(detail=False, methods=['post'], url_path='import', permission_classes=[FinanceOrAdminOnWebsite])
    def import_excel(self, request):
        """POST upload Pom's Excel file to create schedules + entries."""
        from crm_app.services.revenue_recognition_service import RevenueRecognitionService

        file_obj = request.FILES.get('file')
        billing_entity = request.data.get('billing_entity')
        currency = request.data.get('currency')
        clear_existing = request.data.get('clear_existing', '').lower() in ('true', '1', 'yes')

        if not file_obj:
            return Response({'error': 'file is required'}, status=status.HTTP_400_BAD_REQUEST)
        if not billing_entity:
            return Response({'error': 'billing_entity is required'}, status=status.HTTP_400_BAD_REQUEST)
        if not currency:
            return Response({'error': 'currency is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = RevenueRecognitionService()

            # Clear existing schedules if requested
            deleted_count = 0
            if clear_existing:
                deleted_qs = RevenueRecognitionSchedule.objects.filter(billing_entity=billing_entity)
                deleted_count = deleted_qs.count()
                deleted_qs.delete()
                logger.info(f"Cleared {deleted_count} existing schedules for {billing_entity}")

            result = service.import_from_excel(file_obj, billing_entity, currency)
            if deleted_count > 0:
                result['cleared'] = deleted_count
            if 'error' in result:
                return Response(result, status=status.HTTP_400_BAD_REQUEST)
            return Response(result, status=status.HTTP_201_CREATED)
        except Exception as e:
            logger.exception("Revenue recognition import error")
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], url_path='generate', permission_classes=[FinanceOrAdminOnWebsite])
    def generate(self, request):
        """POST auto-generate schedules from CRM invoices."""
        from crm_app.services.revenue_recognition_service import RevenueRecognitionService

        billing_entity = request.data.get('billing_entity')
        year = request.data.get('year')

        if not billing_entity:
            return Response({'error': 'billing_entity is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = RevenueRecognitionService()
            invoices = Invoice.objects.filter(
                status__in=['Sent', 'Paid', 'Overdue'],
            ).select_related('contract__company').prefetch_related('line_items')

            if year:
                invoices = invoices.filter(issue_date__year=int(year))

            # A one-off document issuer must not be routed by customer country
            # or the source contract's default entity.
            invoices = filter_document_entity(invoices, billing_entity)

            total_created = 0
            for invoice in invoices:
                # Skip if already has schedules
                if invoice.recognition_schedules.exists():
                    continue
                created = service.generate_schedule_from_invoice(invoice)
                total_created += len(created)

            return Response({
                'message': f'Generated {total_created} schedules from {invoices.count()} invoices',
                'created': total_created,
            })
        except Exception as e:
            logger.exception("Revenue recognition generate error")
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], url_path='regenerate', permission_classes=[FinanceOrAdminOnWebsite])
    def regenerate(self, request):
        """POST recalculate all entries for a year + entity."""
        from crm_app.services.revenue_recognition_service import RevenueRecognitionService

        year = request.data.get('year')
        billing_entity = request.data.get('billing_entity')

        if not year or not billing_entity:
            return Response({'error': 'year and billing_entity are required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            service = RevenueRecognitionService()
            count = service.regenerate_all_entries(int(year), billing_entity)
            return Response({'message': f'Regenerated {count} entries', 'entries': count})
        except Exception as e:
            logger.exception("Revenue recognition regenerate error")
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['patch'], url_path=r'schedules/(?P<pk>\d+)/update', permission_classes=[FinanceOrAdminOnWebsite])
    def update_schedule(self, request, pk=None):
        """PATCH modify a schedule and recalculate entries."""
        from crm_app.services.revenue_recognition_service import RevenueRecognitionService
        from decimal import Decimal
        from datetime import datetime

        try:
            schedule = RevenueRecognitionSchedule.objects.get(pk=pk)
        except RevenueRecognitionSchedule.DoesNotExist:
            return Response({'error': 'Schedule not found'}, status=status.HTTP_404_NOT_FOUND)

        new_amount = request.data.get('amount')
        new_end_date = request.data.get('service_period_end')

        try:
            service = RevenueRecognitionService()
            result = service.handle_modification(
                schedule_id=int(pk),
                new_amount=Decimal(str(new_amount)) if new_amount else None,
                new_end_date=datetime.strptime(new_end_date, '%Y-%m-%d').date() if new_end_date else None,
            )
            return Response(result)
        except Exception as e:
            logger.exception("Revenue recognition update error")
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], url_path=r'schedules/(?P<pk>\d+)/cancel', permission_classes=[FinanceOrAdminOnWebsite])
    def cancel_schedule(self, request, pk=None):
        """POST cancel a schedule and remove future entries."""
        from crm_app.services.revenue_recognition_service import RevenueRecognitionService

        try:
            service = RevenueRecognitionService()
            result = service.handle_cancellation(int(pk))
            return Response(result)
        except RevenueRecognitionSchedule.DoesNotExist:
            return Response({'error': 'Schedule not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.exception("Revenue recognition cancel error")
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='deferred-revenue')
    def deferred_revenue(self, request):
        """GET deferred revenue balance for balance sheet integration."""
        from crm_app.services.revenue_recognition_service import RevenueRecognitionService

        year = request.query_params.get('year')
        quarter = request.query_params.get('quarter')
        billing_entity = request.query_params.get('billing_entity')

        if not year or not quarter or not billing_entity:
            return Response(
                {'error': 'year, quarter, and billing_entity are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            service = RevenueRecognitionService()
            currency = request.query_params.get('currency')
            balance = service.get_deferred_revenue_balance(
                int(year), int(quarter), billing_entity, currency
            )
            return Response({
                'deferred_revenue': float(balance),
                'year': int(year),
                'quarter': int(quarter),
                'billing_entity': billing_entity,
            })
        except Exception as e:
            logger.exception("Deferred revenue error")
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='export/excel', permission_classes=[FinanceOrAdminOnWebsite])
    def export_excel(self, request):
        """GET export revenue accrual report in Pom's Excel format."""
        from crm_app.services.revenue_recognition_service import RevenueRecognitionService
        from crm_app.services.finance_export_service import FinanceExportService

        year = request.query_params.get('year')
        billing_entity = request.query_params.get('billing_entity')

        if not year or not billing_entity:
            return Response({'error': 'year and billing_entity are required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            year = int(year)
            service = RevenueRecognitionService()
            rows = service.get_schedules_detail(year, billing_entity)
            summary = service.get_quarterly_summary(year, billing_entity)

            export_service = FinanceExportService()
            excel_buffer = export_service.generate_revenue_accrual_excel(
                rows, summary, year, billing_entity,
                summary.get('currency', 'THB' if billing_entity == 'bmasia_th' else 'USD')
            )

            entity_label = 'BMAT' if billing_entity == 'bmasia_th' else 'BMAL'
            filename = f"Revenue_Accrual_{entity_label}_{year}.xlsx"

            response = HttpResponse(
                excel_buffer.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response
        except Exception as e:
            logger.exception("Revenue accrual export error")
            return Response({'error': internal_error_text(request, e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class EmailLogViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only API for email delivery tracking"""
    serializer_class = EmailLogSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['company', 'contact', 'contract', 'invoice', 'quote', 'status', 'email_type']
    ordering = ['-created_at']
    ordering_fields = ['created_at', 'sent_at', 'opened_at']

    def get_queryset(self):
        return EmailLog.objects.select_related(
            'company', 'contact', 'contract', 'invoice', 'quote'
        ).all()


import base64
from django.views.decorators.cache import never_cache

# 1x1 transparent GIF (43 bytes)
TRACKING_PIXEL = base64.b64decode(
    'R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7'
)

@csrf_exempt
@never_cache
def email_tracking_pixel(request, token):
    """
    Unauthenticated endpoint that serves a 1x1 transparent GIF.
    When loaded by an email client, records the open event.
    """
    try:
        email_log = EmailLog.objects.get(tracking_token=token)
        if not email_log.opened_at:
            email_log.opened_at = timezone.now()
            if email_log.status in ('sent', 'pending'):
                email_log.status = 'opened'
            email_log.save(update_fields=['opened_at', 'status'])
    except EmailLog.DoesNotExist:
        pass  # Silently ignore invalid tokens

    response = HttpResponse(TRACKING_PIXEL, content_type='image/gif')
    response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response['Pragma'] = 'no-cache'
    return response


class ResearchLeadViewSet(viewsets.ReadOnlyModelViewSet):
    """Leads proposed by the weekly lead-research routine, for a person to approve or reject.

    Approving creates the company, contact (only with a published business email)
    and opportunity, then lets the existing new_opportunity prospect sequences
    enroll it; their AI emails still wait in AI Email Drafts. Nothing is sent here.
    """
    queryset = ResearchLead.objects.select_related(
        'matched_company', 'opportunity', 'reviewed_by', 'run',
    ).all()
    serializer_class = ResearchLeadSerializer
    permission_classes = [IsAuthenticated, IsSalesOrAdmin, WritesOnWebsite]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter, filters.SearchFilter]
    filterset_fields = ['status', 'segment', 'country', 'suggested_product', 'run']
    search_fields = ['venue_name', 'brand_or_group', 'city', 'signal']
    ordering_fields = ['score', 'created_at']
    ordering = ['-score', '-created_at']

    # Agents (the weekly subscription session) may propose leads and record outreach;
    # approve and reject stay with a person on the website.
    AGENT_ACTIONS = frozenset({'submit', 'record_outreach'})

    def get_permissions(self):
        if getattr(self, 'action', None) in self.AGENT_ACTIONS:
            from .request_policy import AgentOrPersonMayProposeLeads
            return [IsAuthenticated(), IsSalesOrAdmin(), AgentOrPersonMayProposeLeads()]
        return super().get_permissions()

    @action(detail=False, methods=['post'])
    def submit(self, request):
        """Queue leads researched outside the CRM. Body: {"leads": [record_lead objects
        plus optional email_subject / email_body_html]}. Returns saved and skipped."""
        from .services.lead_research_service import submit_leads
        try:
            run = submit_leads(request.data.get('leads'), request.user)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'run': str(run.id),
            'saved': ResearchLeadSerializer(run.saved_leads, many=True).data,
            'skipped': [{'venue_name': venue, 'reason': reason} for venue, reason in run.overlaps],
            'duplicates_skipped': run.duplicates_skipped,
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def record_outreach(self, request, pk=None):
        """Body: {"state": "gmail_draft" | "sent", "message_id": "..."} for an approved lead."""
        from .services.lead_research_service import record_outreach
        lead = self.get_object()
        try:
            lead = record_outreach(lead, request.user, request.data.get('state', ''),
                                   request.data.get('message_id', ''))
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ResearchLeadSerializer(lead).data)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        from .services.lead_research_service import approve_lead
        lead = self.get_object()
        service_type = request.data.get('service_type') or None
        if service_type not in (None, 'beatbreeze', 'soundtrack'):
            return Response({'error': 'service_type must be beatbreeze or soundtrack'},
                            status=status.HTTP_400_BAD_REQUEST)
        edits = {}
        for field in ('email_subject', 'email_body_html'):
            if isinstance(request.data.get(field), str):
                edits[field] = request.data[field]
        try:
            lead, enrolled = approve_lead(lead, request.user, service_type=service_type, **edits)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        data = dict(ResearchLeadSerializer(lead).data)
        data['sequence_enrollment_requested'] = bool(enrolled)
        return Response(data)

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        from .services.lead_research_service import reject_lead
        lead = self.get_object()
        try:
            lead = reject_lead(lead, request.user, request.data.get('reason', ''))
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ResearchLeadSerializer(lead).data)

    @action(detail=False, methods=['get'])
    def pending_count(self, request):
        return Response({'count': ResearchLead.objects.filter(status='new').count()})


class LeadResearchRunViewSet(viewsets.ReadOnlyModelViewSet):
    """History of lead-research runs (counts, tokens used, errors)."""
    queryset = LeadResearchRun.objects.all()
    serializer_class = LeadResearchRunSerializer
    permission_classes = [IsAuthenticated, IsSalesOrAdmin]
