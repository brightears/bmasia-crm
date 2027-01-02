import re
from copy import copy

from rest_framework import serializers
from django.contrib.auth import authenticate
from django.utils import timezone
from django.db import IntegrityError, transaction
from django.db.models import Sum
from .dates import business_today
from .models import (
    User, Company, Contact, Note, Task, TaskComment, AuditLog,
    Opportunity, OpportunityActivity, Contract, ContractLineItem, Invoice, InvoiceLineItem, Zone, ContractZone,
    Quote, QuoteLineItem, QuoteAttachment, QuoteActivity,
    EmailCampaign, CampaignRecipient, EmailTemplate,
    EmailSequence, SequenceStep, SequenceEnrollment, SequenceStepExecution,
    CustomerSegment, Ticket, TicketComment, TicketAttachment,
    KBCategory, KBTag, KBArticle, KBArticleView, KBArticleRating,
    KBArticleRelation, KBArticleAttachment, TicketKBArticle,
    Device, ClientTechDetail, StaticDocument,
    ContractTemplate, ServicePackageItem, CorporatePdfTemplate, ContractDocument,
    SeasonalTriggerDate,
    MonthlyRevenueSnapshot, MonthlyRevenueTarget, ContractRevenueEvent,
    Vendor, ExpenseCategory, RecurringExpense, ExpenseEntry,
    ContractServiceLocation,
    EmailLog,
    ProspectSequence, ProspectSequenceStep, ProspectEnrollment, ProspectStepExecution,
    ProspectReply, AIEmailDraft,
    LeadResearchRun, ResearchLead,
)
from .password_rules import password_problem


class UserSerializer(serializers.ModelSerializer):
    """Serializer for User model with role-based field access"""
    password = serializers.CharField(write_only=True, required=False, min_length=8)
    smtp_password = serializers.CharField(write_only=True, required=False, allow_blank=True)
    smtp_configured = serializers.SerializerMethodField()
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'email', 'first_name', 'last_name', 'full_name',
            'role', 'phone', 'department', 'is_active',
            'smtp_email', 'smtp_password', 'smtp_configured',
            'avatar_url', 'last_login', 'date_joined', 'password'
        ]
        read_only_fields = ['id', 'last_login', 'date_joined']
        extra_kwargs = {
            'smtp_email': {'required': False},
            'smtp_password': {'required': False, 'write_only': True},
        }

    def get_smtp_configured(self, obj):
        """Check if user has SMTP configured"""
        return bool(obj.smtp_email and obj.smtp_password)

    def get_full_name(self, obj):
        """Return full name or username as fallback"""
        return f"{obj.first_name} {obj.last_name}".strip() or obj.username

    def create(self, validated_data):
        """Create user with hashed password"""
        password = validated_data.pop('password', None)
        user = User(**validated_data)
        if password:
            user.set_password(password)
        user.save()
        return user

    def update(self, instance, validated_data):
        """Update user with password hashing if provided"""
        password = validated_data.pop('password', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if password:
            instance.set_password(password)
        instance.save()
        return instance

    def validate(self, attrs):
        """A new password follows AUTH_PASSWORD_VALIDATORS, compared with the details as they will be saved."""
        if attrs.get('password'):
            details = ('username', 'email', 'first_name', 'last_name')
            user = User(**{name: attrs.get(name, getattr(self.instance, name, '')) for name in details})
            problem = password_problem(attrs['password'], user)
            if problem:
                raise serializers.ValidationError({'password': [problem]})
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')

        # Hide sensitive fields from non-admin users
        if request and request.user.is_authenticated and request.user.role != 'Admin':
            if request.user != instance:
                data.pop('phone', None)
                data.pop('email', None)
                data.pop('smtp_email', None)

        return data


class ContactSerializer(serializers.ModelSerializer):
    """Serializer for Contact model with enhanced validation"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    # Preserve the supplied display format; validate its digits separately.
    phone = serializers.CharField(required=False, allow_blank=True, max_length=20)
    
    class Meta:
        model = Contact
        fields = [
            'id', 'company', 'company_name', 'name', 'email', 'phone', 'mobile',
            'title', 'department', 'contact_type', 'is_primary', 'is_active',
            'preferred_contact_method', 'linkedin_url', 'notes', 'last_contacted',
            'created_at', 'updated_at',
            # Granular email preferences
            'receives_notifications',
            'receives_renewal_emails', 'receives_seasonal_emails',
            'receives_payment_emails', 'receives_quarterly_emails',
            'receives_soundtrack_alerts',
            # Document email preferences
            'receives_quote_emails', 'receives_contract_emails',
            'receives_invoice_emails',
            # The send window needs it to find the billing contacts as the server does
            'notification_types',
        ]
        read_only_fields = ['id', 'notification_types', 'created_at', 'updated_at']
    
    def validate_phone(self, value):
        if not value:
            return value
        compact = re.sub(r"[ ()-]", "", value)
        if (not re.fullmatch(r"\+?[0-9 ()-]+", value)
                or not re.fullmatch(r"\+?[0-9]{9,15}", compact)):
            raise serializers.ValidationError(
                "Enter 9 to 15 digits, optionally starting with +. "
                "Spaces, hyphens and parentheses are allowed."
            )
        return value

    def validate_email(self, value):
        """Ensure email is unique within the company"""
        company = self.initial_data.get('company')
        if company:
            existing = Contact.objects.filter(
                company=company, 
                email=value
            ).exclude(pk=self.instance.pk if self.instance else None)
            
            if existing.exists():
                raise serializers.ValidationError(
                    "A contact with this email already exists for this company."
                )
        return value


class DeviceSerializer(serializers.ModelSerializer):
    """Serializer for Device model"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    zone_count = serializers.IntegerField(read_only=True)
    zones = serializers.SerializerMethodField()

    class Meta:
        model = Device
        fields = [
            'id', 'company', 'company_name', 'name', 'device_type',
            'model_info', 'notes', 'zone_count', 'zones',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_zones(self, obj):
        """Return list of zone names running on this device"""
        return [{'id': str(z.id), 'name': z.name} for z in obj.zones.all()]


class ClientTechDetailSerializer(serializers.ModelSerializer):
    """Serializer for ClientTechDetail model — per-outlet technical specifications"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    zone_name = serializers.CharField(source='zone.name', read_only=True, allow_null=True)

    class Meta:
        model = ClientTechDetail
        fields = [
            'id', 'company', 'company_name', 'zone', 'zone_name',
            'outlet_name', 'platform_type', 'syb_account_type',
            'anydesk_id', 'teamviewer_id', 'ultraviewer_id', 'other_remote_id',
            'system_type', 'soundcard_channel', 'bms_license', 'additional_hardware',
            'install_date', 'commencement_date', 'activation_date', 'lim_source', 'expiry_date',
            'pc_name', 'pc_make', 'pc_model', 'pc_type',
            'operating_system', 'os_type',
            'ram', 'cpu_type', 'cpu_speed',
            'cpu_cores', 'hdd_c', 'hdd_d', 'network_type',
            'amplifiers', 'distribution', 'speakers', 'other_equipment',
            'music_spec_link', 'syb_schedules_link',
            'comments',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class ZoneSerializer(serializers.ModelSerializer):
    """Serializer for Zone model"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    device_display_name = serializers.CharField(source='device.name', read_only=True, allow_null=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    soundtrack_account_id = serializers.CharField(source='company.soundtrack_account_id', read_only=True)

    # NEW FIELDS for contracts
    current_contract = serializers.SerializerMethodField()
    contract_count = serializers.SerializerMethodField()

    class Meta:
        model = Zone
        fields = [
            'id', 'company', 'company_name', 'device', 'device_display_name', 'name', 'platform',
            'status', 'status_display', 'soundtrack_account_id', 'soundtrack_zone_id',
            'soundtrack_admin_email', 'device_name', 'last_seen_online', 'notes', 'last_api_sync',
            'is_online', 'current_contract', 'contract_count',
            'is_orphaned', 'orphaned_at',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'soundtrack_account_id', 'last_api_sync', 'is_orphaned', 'orphaned_at', 'created_at', 'updated_at']

    def get_current_contract(self, obj):
        """Get the currently active contract for this zone"""
        active_link = obj.get_current_link()
        if active_link:
            return {
                'id': str(active_link.contract.id),
                'contract_number': active_link.contract.contract_number,
                'status': active_link.contract.status,
                'start_date': active_link.start_date,
                'end_date': active_link.end_date,
            }
        return None

    def get_contract_count(self, obj):
        """Total number of contracts this zone has been linked to"""
        links = getattr(obj, '_prefetched_zone_links', None)  # set by the list querysets
        if links is not None:
            return len(links)
        return obj.zone_contracts.count()


# SubscriptionPlanSerializer removed - use ContractSerializer with service_type instead


class CompanySerializer(serializers.ModelSerializer):
    """Serializer for Company model with related data"""
    contacts = serializers.SerializerMethodField()
    zones = serializers.SerializerMethodField()
    zones_summary = serializers.SerializerMethodField()
    subscription_summary = serializers.SerializerMethodField()
    primary_contact = serializers.SerializerMethodField()
    total_contract_value = serializers.ReadOnlyField()
    active_contract_value_by_currency = serializers.ReadOnlyField()
    full_address = serializers.ReadOnlyField()
    avg_zones_per_location = serializers.ReadOnlyField()
    opportunities_count = serializers.SerializerMethodField()
    active_contracts_count = serializers.SerializerMethodField()
    is_self_signup = serializers.SerializerMethodField()

    # Corporate structure fields
    parent_company_name = serializers.CharField(source='parent_company.name', read_only=True, allow_null=True)
    is_subsidiary = serializers.SerializerMethodField()
    child_companies_count = serializers.SerializerMethodField()

    class Meta:
        model = Company
        fields = [
            'id', 'name', 'legal_entity_name', 'country', 'website', 'industry',
            'location_count', 'music_zone_count', 'avg_zones_per_location',
            'contracted_product', 'contracted_zone_count', 'contracted_synced_at',
            'soundtrack_account_id', 'is_active', 'seasonal_emails_enabled',
            'soundtrack_offline_alerts_enabled', 'notes', 'it_notes',
            'address_line1', 'address_line2', 'city', 'state', 'postal_code',
            'phone', 'email', 'tax_id', 'branch',
            'billing_entity', 'full_address', 'total_contract_value', 'active_contract_value_by_currency',
            'contacts', 'zones', 'zones_summary',
            'subscription_summary', 'primary_contact', 'opportunities_count',
            'active_contracts_count', 'is_self_signup',
            # Corporate structure
            'parent_company', 'parent_company_name', 'is_corporate_parent',
            'is_subsidiary', 'child_companies_count',
            # Client-care summary: written only by the Cara bearer endpoint.
            'care_summary', 'care_summary_updated_at', 'care_summary_updated_by',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'created_at', 'updated_at',
            'care_summary', 'care_summary_updated_at', 'care_summary_updated_by',
        ]

    def to_representation(self, instance):
        """Override to handle errors in nested serializers gracefully"""
        try:
            data = super().to_representation(instance)
            return data
        except Exception as e:
            # If complete serialization fails, return a minimal safe representation
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Error serializing company {instance.id}: {str(e)}")

            # Return minimal safe data
            return {
                'id': instance.id,
                'name': instance.name,
                'country': instance.country,
                'is_active': instance.is_active,
                'contacts': [],
                'zones': [],
                'zones_summary': 'Error loading data',
                'primary_contact': None,
                'opportunities_count': 0,
                'active_contracts_count': 0,
            }

    def get_is_self_signup(self, obj) -> bool:
        """Linked to a Beat Breeze account that the customer opened online."""
        from beat_breeze_link.signups import is_self_signup
        return is_self_signup(obj)

    def get_contacts(self, obj):
        """Get all contacts with error handling"""
        try:
            contacts = obj.contacts.all()
            return ContactSerializer(contacts, many=True).data
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Error serializing contacts for company {obj.id}: {str(e)}")
            return []

    def get_zones(self, obj):
        """Get all zones with error handling"""
        try:
            zones = obj.zones.all()
            return ZoneSerializer(zones, many=True).data
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Error serializing zones for company {obj.id}: {str(e)}")
            return []

    def get_primary_contact(self, obj):
        try:
            # The company list prefetches the same filter in the same order (list_querysets.py):
            # by name, then id, so two primaries with the same name never swap between requests.
            prefetched = getattr(obj, '_prefetched_primary_contacts', None)
            if prefetched is not None:
                primary = prefetched[0] if prefetched else None
            else:
                primary = obj.contacts.filter(is_primary=True, is_active=True).order_by(
                    'name', 'pk').first()
            if primary:
                return ContactSerializer(primary).data
            return None
        except Exception as e:
            # Log the error but don't crash the entire serialization
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Error serializing primary contact for company {obj.id}: {str(e)}")
            return None

    def get_opportunities_count(self, obj):
        try:
            if hasattr(obj, '_list_open_opportunities_count'):  # annotated by the company list
                return obj._list_open_opportunities_count
            return obj.opportunities.open().count()
        except Exception:
            return 0

    def get_active_contracts_count(self, obj):
        try:
            prefetched = getattr(obj, '_prefetched_active_contracts', None)  # company list
            if prefetched is not None:
                return len(prefetched)
            return obj.contracts.filter(Contract.counts_as_active()).count()
        except Exception:
            return 0

    def get_subscription_summary(self, obj):
        """Get a summary of active contracts/subscriptions"""
        try:
            # The company list prefetches the active contracts in the default order
            # (-start_date), the order the query below iterates in.
            active_contracts = getattr(obj, '_prefetched_active_contracts', None)
            if active_contracts is None:
                active_contracts = obj.contracts.filter(Contract.counts_as_active())
            if not active_contracts:
                return "No active subscriptions"

            contract_types = {}
            for contract in active_contracts:
                contract_type = contract.contract_type
                contract_types[contract_type] = contract_types.get(contract_type, 0) + 1

            summary_parts = []
            for contract_type, count in contract_types.items():
                if count > 1:
                    summary_parts.append(f"{count} {contract_type}")
                else:
                    summary_parts.append(contract_type)

            return ", ".join(summary_parts)
        except Exception:
            return "Error loading subscriptions"

    def get_zones_summary(self, obj):
        """Get a summary of zone statuses"""
        try:
            zones = obj.zones.all()
            if not zones:
                return "No zones configured"

            status_counts = {}
            for zone in zones:
                status = zone.get_status_display()
                status_counts[status] = status_counts.get(status, 0) + 1

            summary_parts = []
            for status, count in status_counts.items():
                summary_parts.append(f"{count} {status}")

            return ", ".join(summary_parts)
        except Exception:
            return "Error loading zones"

    def get_is_subsidiary(self, obj):
        """Check if company is a subsidiary (has a parent)"""
        return obj.parent_company is not None

    def get_child_companies_count(self, obj):
        """Count of child companies (only for corporate parents)"""
        if obj.is_corporate_parent:
            return obj.child_companies.count()
        return 0


class NoteSerializer(serializers.ModelSerializer):
    """Serializer for Note model"""
    author_name = serializers.CharField(source='author.get_full_name', read_only=True)
    company_name = serializers.CharField(source='company.name', read_only=True)
    contact_name = serializers.CharField(source='contact.name', read_only=True)
    
    class Meta:
        model = Note
        fields = [
            'id', 'company', 'company_name', 'author', 'author_name',
            'contact', 'contact_name', 'note_type', 'priority', 'title', 'text',
            'is_private', 'follow_up_date', 'tags', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'author', 'created_at', 'updated_at']
    
    def create(self, validated_data):
        validated_data['author'] = self.context['request'].user
        return super().create(validated_data)


class TaskCommentSerializer(serializers.ModelSerializer):
    """Serializer for TaskComment model"""
    user_name = serializers.CharField(source='user.get_full_name', read_only=True)

    class Meta:
        model = TaskComment
        fields = ['id', 'task', 'user', 'user_name', 'comment', 'created_at', 'updated_at']
        read_only_fields = ['id', 'user', 'created_at', 'updated_at']


class TaskSerializer(serializers.ModelSerializer):
    """Serializer for Task model"""
    assigned_to_name = serializers.CharField(source='assigned_to.get_full_name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.get_full_name', read_only=True)
    company_name = serializers.CharField(source='company.name', read_only=True)
    related_opportunity_name = serializers.CharField(source='related_opportunity.name', read_only=True)
    related_contract_number = serializers.CharField(source='related_contract.contract_number', read_only=True)
    related_contact_name = serializers.CharField(source='related_contact.name', read_only=True)
    is_overdue = serializers.ReadOnlyField()
    comments = TaskCommentSerializer(many=True, read_only=True)

    class Meta:
        model = Task
        fields = [
            'id', 'company', 'company_name', 'assigned_to', 'assigned_to_name',
            'created_by', 'created_by_name', 'title', 'description',
            'priority', 'status', 'task_type', 'due_date', 'completed_at',
            'related_opportunity', 'related_opportunity_name',
            'related_contract', 'related_contract_number',
            'related_contact', 'related_contact_name',
            'is_overdue', 'comments', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_by', 'completed_at', 'created_at', 'updated_at']

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)


class OpportunityActivitySerializer(serializers.ModelSerializer):
    """Serializer for OpportunityActivity model"""
    user_name = serializers.CharField(source='user.get_full_name', read_only=True)
    contact_name = serializers.CharField(source='contact.name', read_only=True)
    
    class Meta:
        model = OpportunityActivity
        fields = [
            'id', 'opportunity', 'user', 'user_name', 'contact', 'contact_name',
            'activity_type', 'subject', 'description', 'duration_minutes',
            'outcome', 'next_steps', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'user', 'created_at', 'updated_at']
    
    def create(self, validated_data):
        validated_data['user'] = self.context['request'].user
        return super().create(validated_data)


class OpportunitySerializer(serializers.ModelSerializer):
    """Serializer for Opportunity model with analytics"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_billing_entity = serializers.CharField(source='company.billing_entity', read_only=True)
    owner_name = serializers.CharField(source='owner.get_full_name', read_only=True)
    weighted_value = serializers.ReadOnlyField()
    days_in_stage = serializers.ReadOnlyField()
    is_overdue = serializers.ReadOnlyField()
    # What counts when currency or market is left blank on the deal.
    effective_currency = serializers.ReadOnlyField()
    effective_market = serializers.ReadOnlyField()
    partner_company_name = serializers.CharField(source='partner_company.name', read_only=True, default=None)
    is_duplicate = serializers.ReadOnlyField()
    duplicate_of_name = serializers.CharField(source='duplicate_of.name', read_only=True, default=None)
    activities = OpportunityActivitySerializer(many=True, read_only=True)
    recent_activities = serializers.SerializerMethodField()

    class Meta:
        model = Opportunity
        fields = [
            'id', 'company', 'company_name', 'company_billing_entity', 'name', 'service_type', 'stage', 'expected_value',
            'currency', 'effective_currency', 'deal_kind', 'market', 'effective_market', 'zone_count',
            'is_partner', 'partner_company', 'partner_company_name',
            'probability', 'owner', 'owner_name', 'lead_source', 'contact_method',
            'last_contact_date', 'follow_up_date', 'next_step', 'expected_close_date',
            'actual_close_date', 'lost_reason', 'duplicate_of', 'duplicate_of_name', 'is_duplicate',
            'notes', 'is_active', 'competitors',
            'pain_points', 'decision_criteria', 'stage_changed_at', 'weighted_value', 'days_in_stage',
            'is_overdue', 'activities', 'recent_activities', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def validate(self, attrs):
        """The parts of a duplicate mark fit together, and a deal added as closed has a closing date."""
        deal = copy(self.instance) if self.instance else Opportunity()
        touched = {'stage', 'lost_reason', 'duplicate_of', 'is_active'} & set(attrs)
        for name in touched:
            setattr(deal, name, attrs[name])
        if touched:
            marks = attrs.get('duplicate_of') or attrs.get('lost_reason') == Opportunity.DUPLICATE
            if marks and deal.stage != 'Lost' and 'stage' not in attrs:
                raise serializers.ValidationError(
                    {'stage': 'Set the stage to Lost in the same change that marks a deal as a duplicate.'})
            problem = deal.duplicate_problem()
            if problem:
                raise serializers.ValidationError(problem)
        if (self.instance is None and deal.stage in Opportunity.CLOSED_STAGES
                and not attrs.get('actual_close_date')):
            from crm_app.auth_observability import JWT, SESSION, auth_method
            if auth_method(self.context.get('request')) not in (JWT, SESSION):
                # An agent may be recording a deal that closed long ago; today would be a guess.
                raise serializers.ValidationError(
                    {'actual_close_date': f'Give the date this deal was {deal.stage.lower()}.'})
            attrs['actual_close_date'] = business_today()
        return attrs

    def get_recent_activities(self, obj):
        recent = obj.activities.all()[:5]
        return OpportunityActivitySerializer(recent, many=True).data


class InvoiceLineItemSerializer(serializers.ModelSerializer):
    """Serializer for InvoiceLineItem model"""
    id = serializers.UUIDField(read_only=True)
    # Writable so an agent can create a line item standalone via MCP (was read_only). Optional
    # because nested creation sets the parent explicitly (self-audit 2026-07-02).
    invoice = serializers.PrimaryKeyRelatedField(queryset=Invoice.objects.all(), required=False, allow_null=True)

    class Meta:
        model = InvoiceLineItem
        fields = [
            'id', 'invoice', 'product_service', 'description', 'quantity', 'unit_price',
            'tax_rate', 'line_total', 'service_period_start', 'service_period_end',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'line_total', 'created_at', 'updated_at']
        extra_kwargs = {
            'invoice': {'required': False}
        }


class InvoiceSerializer(serializers.ModelSerializer):
    """Serializer for Invoice model with nested line items"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    effective_billing_entity = serializers.ReadOnlyField()
    contract = serializers.PrimaryKeyRelatedField(queryset=Contract.objects.all(), required=False, allow_null=True)
    contract_number = serializers.SerializerMethodField()
    days_overdue = serializers.ReadOnlyField()
    is_overdue = serializers.ReadOnlyField()
    line_items = InvoiceLineItemSerializer(many=True, required=False)

    class Meta:
        model = Invoice
        fields = [
            'id', 'company', 'company_name', 'contract', 'contract_number', 'invoice_number',
            'status', 'issue_date', 'due_date', 'paid_date',
            'service_period_start', 'service_period_end',
            'amount', 'tax_amount',
            'discount_amount', 'total_amount', 'currency', 'billing_entity', 'effective_billing_entity', 'payment_terms', 'payment_terms_text',
            'property_name', 'payment_method', 'transaction_id', 'notes', 'days_overdue', 'is_overdue',
            'first_reminder_sent', 'second_reminder_sent', 'final_notice_sent',
            'receipt_number', 'receipt_sent',
            'line_items', 'created_at', 'updated_at'
        ]
        # receipt_number is issued only by mark_paid (crm_app/services/invoice_payments.py).
        read_only_fields = ['id', 'created_at', 'updated_at', 'receipt_number']

    def get_contract_number(self, obj):
        return obj.contract.contract_number if obj.contract else None

    def validate_status(self, value):
        """Paid is reached only through mark_paid, which dates the payment and numbers the receipt."""
        current = self.instance.status if self.instance is not None else None
        if value == 'Paid' and current != 'Paid':
            raise serializers.ValidationError(
                'An invoice is marked paid only with "Mark as paid", which records the payment date and '
                'issues the receipt number. Payments are recorded by a person in the CRM (Invoices → '
                'Mark as paid; API: POST /api/v1/invoices/{id}/mark_paid/). An agent cannot set Paid: '
                'tell the person which invoice was paid and the payment date.'
            )
        return value

    def validate(self, attrs):
        self._refuse_backward_status(attrs.get('status'))
        if self.instance is not None and {'billing_entity', 'company'} & set(attrs):
            from types import SimpleNamespace
            from crm_app.services.document_context import effective_billing_entity
            candidate = SimpleNamespace(
                company=attrs.get('company', self.instance.company),
                billing_entity=attrs.get('billing_entity', self.instance.billing_entity),
            )
            try:
                changes_issuer = effective_billing_entity(candidate) != effective_billing_entity(self.instance)
            except ValueError as exc:
                raise serializers.ValidationError({'billing_entity': str(exc)})
            if changes_issuer and (
                self.instance.status != 'Draft'
                or self.instance.receipt_number
                or self.instance.receipt_sent
                or self.instance.recognition_schedules.exists()
            ):
                raise serializers.ValidationError({
                    'billing_entity': (
                        'Issuer cannot be changed on an issued invoice or one with a receipt '
                        'or revenue-recognition schedule. Use an explicitly approved reissue '
                        'and accounting-reconciliation workflow; historical records remain unchanged.'
                    ),
                })
        return attrs

    def _refuse_backward_status(self, value):
        """A plain update follows crm_app/services/invoice_status.py, the rule every writer uses.

        (Paid itself is reached only through mark_paid, see validate_status.)
        """
        from crm_app.services.invoice_status import plain_update_refusal
        current = self.instance.status if self.instance is not None else None
        reason = plain_update_refusal(current, value)
        if reason:
            raise serializers.ValidationError({'status': reason})

    @transaction.atomic
    def create(self, validated_data):
        """Create invoice with nested line items"""
        line_items_data = validated_data.pop('line_items', [])
        contract = validated_data.get('contract')
        company = validated_data.get('company')
        if (
            'billing_entity' not in validated_data
            and contract is not None
            and company is not None
            and contract.company_id == company.pk
        ):
            # Inherit an explicit contract issuer only on creation. Supplying
            # blank deliberately requests Company fallback, and updates never
            # silently change the issuer of an existing invoice.
            validated_data['billing_entity'] = contract.billing_entity
        invoice = Invoice.objects.create(**validated_data)
        # Lines sent back as read name their invoice; pop it so it can't clash with invoice=invoice.
        for item_data in line_items_data:
            item_data.pop('invoice', None)
            InvoiceLineItem.objects.create(invoice=invoice, **item_data)
        return invoice

    @transaction.atomic
    def update(self, instance, validated_data):
        """Update invoice and handle nested line items"""
        line_items_data = validated_data.pop('line_items', None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if line_items_data is not None:
            instance.line_items.all().delete()
            for item_data in line_items_data:
                item_data.pop('invoice', None)
                InvoiceLineItem.objects.create(invoice=instance, **item_data)

        return instance


class ContractZoneSerializer(serializers.ModelSerializer):
    """
    Serializer for ContractZone intermediate model.
    Shows the relationship between a contract and a zone with historical tracking.
    """
    zone_id = serializers.UUIDField(source='zone.id', read_only=True)
    zone_name = serializers.CharField(source='zone.name', read_only=True)
    zone_platform = serializers.CharField(source='zone.platform', read_only=True)
    zone_status = serializers.CharField(source='zone.status', read_only=True)
    contract_number = serializers.CharField(source='contract.contract_number', read_only=True)
    company_name = serializers.CharField(source='contract.company.name', read_only=True)

    class Meta:
        model = ContractZone
        fields = [
            'id', 'contract', 'contract_number', 'zone', 'zone_id', 'zone_name',
            'zone_platform', 'zone_status', 'company_name',
            'start_date', 'end_date', 'is_active', 'notes',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']


# Contract Content Management Serializers (defined before ContractSerializer which uses them)
# ============================================================================

class ServicePackageItemSerializer(serializers.ModelSerializer):
    """Serializer for ServicePackageItem model"""
    class Meta:
        model = ServicePackageItem
        fields = ['id', 'name', 'description', 'is_standard', 'display_order']


class ContractDocumentSerializer(serializers.ModelSerializer):
    """Serializer for ContractDocument model"""
    uploaded_by_name = serializers.CharField(source='uploaded_by.get_full_name', read_only=True, default='')
    contract_number = serializers.CharField(source='contract.contract_number', read_only=True)

    class Meta:
        model = ContractDocument
        fields = ['id', 'contract', 'contract_number', 'document_type', 'title',
                  'file', 'is_official', 'is_signed', 'signed_date',
                  'uploaded_by', 'uploaded_by_name', 'uploaded_at', 'notes']
        read_only_fields = ['uploaded_at', 'uploaded_by']


class ContractLineItemSerializer(serializers.ModelSerializer):
    """Serializer for ContractLineItem model"""
    id = serializers.UUIDField(read_only=True)
    # Writable so an agent can create a line item standalone via MCP (was read_only). Optional
    # because nested creation sets the parent explicitly (self-audit 2026-07-02).
    contract = serializers.PrimaryKeyRelatedField(queryset=Contract.objects.all(), required=False, allow_null=True)

    class Meta:
        model = ContractLineItem
        fields = [
            'id', 'contract', 'product_service', 'description', 'quantity',
            'unit_price', 'discount_percentage', 'tax_rate', 'line_total',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'line_total', 'created_at', 'updated_at']
        extra_kwargs = {
            'contract': {'required': False}
        }


class ContractServiceLocationSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    contract = serializers.PrimaryKeyRelatedField(
        queryset=Contract.objects.all(),
        required=False,
    )

    class Meta:
        model = ContractServiceLocation
        fields = [
            'id', 'contract', 'location_name', 'platform', 'sort_order',
            'custom_service_name', 'price',
        ]

    def validate(self, attrs):
        if self.instance is None and self.parent is None and not attrs.get('contract'):
            raise serializers.ValidationError({
                'contract': 'This field is required when creating a service location directly.'
            })
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        instance = super().create(validated_data)
        self._validate_parent_pricing(instance.contract)
        return instance

    @transaction.atomic
    def update(self, instance, validated_data):
        validated_data.pop('id', None)
        validated_data.pop('contract', None)
        instance = super().update(instance, validated_data)
        self._validate_parent_pricing(instance.contract)
        return instance

    @staticmethod
    def _validate_parent_pricing(contract):
        from crm_app.services.contract_service_locations import (
            pricing_mismatch_message,
            service_location_pricing_mismatch,
        )

        mismatch = service_location_pricing_mismatch(contract)
        if mismatch:
            raise serializers.ValidationError(pricing_mismatch_message(mismatch))


class ContractSerializer(serializers.ModelSerializer):
    """Serializer for Contract model with renewal tracking"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    effective_billing_entity = serializers.ReadOnlyField()
    opportunity_name = serializers.CharField(source='opportunity.name', read_only=True)
    quote_number = serializers.CharField(source='quote.quote_number', read_only=True, allow_null=True)
    days_until_expiry = serializers.ReadOnlyField()
    is_expiring_soon = serializers.ReadOnlyField()
    monthly_value = serializers.ReadOnlyField()
    invoices = InvoiceSerializer(many=True, read_only=True)
    paid_invoices_count = serializers.SerializerMethodField()
    outstanding_amount = serializers.SerializerMethodField()

    # Line items (nested, like Invoice/Quote)
    line_items = ContractLineItemSerializer(many=True, required=False)

    # Service locations (simple zone entries for PDF)
    service_locations = ContractServiceLocationSerializer(many=True, required=False)
    replace_service_locations = serializers.BooleanField(
        write_only=True,
        required=False,
        default=False,
        help_text=(
            "Full-replacement mode: service_locations is the complete intended list. Existing "
            "rows omitted from it are deleted only when their ids are also listed in "
            "remove_service_location_ids; otherwise the update is refused and nothing changes. "
            "Without this flag, service_locations performs ID-aware partial upserts and never "
            "deletes omitted rows."
        ),
    )
    remove_service_location_ids = serializers.ListField(
        child=serializers.UUIDField(),
        write_only=True,
        required=False,
        allow_empty=True,
        help_text=(
            "Ids of this contract's existing service-location rows to delete. Deleting a row "
            "always requires naming it here, in either mode."
        ),
    )

    # NEW FIELDS for zones
    contract_zones = ContractZoneSerializer(many=True, read_only=True)
    active_zone_count = serializers.SerializerMethodField()
    total_zone_count = serializers.SerializerMethodField()

    # Soundtrack account ID fields
    soundtrack_account_id = serializers.CharField(required=False, allow_blank=True)
    effective_soundtrack_account_id = serializers.SerializerMethodField()

    # Corporate contract fields
    master_contract_number = serializers.CharField(source='master_contract.contract_number', read_only=True, allow_null=True)
    participation_agreements_count = serializers.SerializerMethodField()

    # Renewal tracking
    renewed_from_contract_number = serializers.CharField(source='renewed_from.contract_number', read_only=True, allow_null=True)
    renewal_count = serializers.SerializerMethodField()

    # Contract Content Management fields
    preamble_template_name = serializers.CharField(source='preamble_template.name', read_only=True, allow_null=True)
    payment_template_name = serializers.CharField(source='payment_template.name', read_only=True, allow_null=True)
    activation_template_name = serializers.CharField(source='activation_template.name', read_only=True, allow_null=True)
    service_items = serializers.PrimaryKeyRelatedField(many=True, queryset=ServicePackageItem.objects.all(), required=False)
    service_items_detail = ServicePackageItemSerializer(source='service_items', many=True, read_only=True)
    contract_documents = ContractDocumentSerializer(many=True, read_only=True)

    class Meta:
        model = Contract
        fields = [
            'id', 'company', 'company_name', 'opportunity', 'opportunity_name',
            'quote', 'quote_number',
            'contract_number', 'contract_type', 'service_type', 'status', 'start_date', 'end_date',
            'sent_date', 'signed_date',
            'value', 'tax_rate', 'tax_amount', 'total_value',
            'currency', 'billing_entity', 'effective_billing_entity', 'auto_renew', 'renewal_period_months', 'is_active',
            'payment_terms', 'payment_schedule', 'billing_frequency', 'discount_percentage', 'notes',
            'renewal_notice_sent', 'renewal_notice_date', 'send_renewal_reminders',
            # Follow-up tracking (unsigned-contract Day-5/Day-10 reminders) — Fix 2026-06-09
            # (Vera, per Cira/Theo build-request via to-vera): absent from this whitelist, so
            # DRF silent-dropped them on update_record (verified on HK-CT26842) — same class as
            # the lifecycle_type fix below. Theo needs them settable for renewal followup-hygiene backfills.
            'first_followup_sent', 'second_followup_sent',
            'renewed_from', 'renewed_from_contract_number', 'renewal_count', 'days_until_expiry',
            'is_expiring_soon', 'monthly_value', 'invoices', 'paid_invoices_count',
            'outstanding_amount', 'contract_zones', 'active_zone_count', 'total_zone_count',
            # Soundtrack account ID fields
            'soundtrack_account_id', 'effective_soundtrack_account_id',
            # Corporate contract fields
            'contract_category', 'master_contract', 'master_contract_number',
            'customer_signatory_name', 'customer_signatory_title', 'additional_customer_signatories',
            'bmasia_signatory_name', 'bmasia_signatory_title', 'custom_terms', 'property_name',
            'participation_agreements_count',
            # Contract Content Management fields
            'preamble_template', 'preamble_template_name', 'preamble_custom',
            'payment_template', 'payment_template_name', 'payment_custom',
            'activation_template', 'activation_template_name', 'activation_custom',
            'service_items', 'service_items_detail', 'custom_service_items',
            'show_zone_pricing_detail', 'price_per_zone',
            'bmasia_contact_name', 'bmasia_contact_email', 'bmasia_contact_title',
            'customer_contact_name', 'customer_contact_email', 'customer_contact_title',
            'contract_documents', 'line_items', 'service_locations', 'replace_service_locations',
            'remove_service_location_ids',
            # Finance tracking — Revenue lifecycle.
            # Fix 2026-05-21 (Lyra, per Cira build-request): these were absent from
            # the whitelist, causing DRF to silent-drop the fields on update. Four
            # confirmed cases (Phoenix Mills, Arnoma, Mercure UAE, ibis Silom)
            # set lifecycle_effective_date + lifecycle_type via update and read
            # them back as null/'' with no validation error. Adding here exposes
            # them for read + write. lifecycle_type_manually_set flag is also
            # surfaced so callers can explicitly mark manual sets and prevent
            # the revenue-tracking auto-management from overwriting them.
            'lifecycle_type', 'lifecycle_type_manually_set', 'lifecycle_effective_date',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'contract_number', 'effective_soundtrack_account_id', 'created_at', 'updated_at']
        extra_kwargs = {
            'contract_number': {'required': False}
        }

    # The contract list annotates the _list_* counts and sums with the same filters and
    # aggregates (services/list_querysets.py); elsewhere they are queried per contract.

    def get_paid_invoices_count(self, obj):
        if hasattr(obj, '_list_paid_invoices_count'):
            return obj._list_paid_invoices_count
        return obj.invoices.filter(status='Paid').count()

    def get_outstanding_amount(self, obj):
        if hasattr(obj, '_list_outstanding_amount'):
            return obj._list_outstanding_amount or 0
        outstanding = obj.invoices.exclude(status__in=('Paid', 'Cancelled')).aggregate(
            total=Sum('total_amount')
        )['total']
        return outstanding or 0

    def get_active_zone_count(self, obj):
        """Count of currently active zones (prefers service_locations)"""
        loc_count = obj.service_locations.count()
        if loc_count > 0:
            return loc_count
        if hasattr(obj, '_list_active_zone_link_count'):
            return obj._list_active_zone_link_count
        return obj.contract_zones.filter(is_active=True).count()

    def get_total_zone_count(self, obj):
        """Total count of all zones (prefers service_locations)"""
        loc_count = obj.service_locations.count()
        if loc_count > 0:
            return loc_count
        return obj.contract_zones.count()

    def get_participation_agreements_count(self, obj):
        """Count of participation agreements under this master contract"""
        if obj.contract_category == 'corporate_master':
            if hasattr(obj, '_list_participation_agreements_count'):
                return obj._list_participation_agreements_count
            return obj.participation_agreements.count()
        return 0

    def get_renewal_count(self, obj):
        """Count how many times this contract has been renewed"""
        if hasattr(obj, '_list_renewal_count'):
            return obj._list_renewal_count
        return obj.renewals.count()

    def get_effective_soundtrack_account_id(self, obj):
        """Get the effective Soundtrack account ID (contract override or company default)"""
        return obj.soundtrack_account_id or obj.company.soundtrack_account_id

    def validate(self, attrs):
        from crm_app.services.contract_player_boxes import player_box_variant_error

        service_type = attrs.get(
            'service_type',
            self.instance.service_type if self.instance is not None else '',
        )
        if 'line_items' in attrs:
            line_items = attrs['line_items']
        elif self.instance is not None:
            line_items = self.instance.line_items.all()
        else:
            line_items = []

        if 'custom_service_items' in attrs:
            custom_items = attrs['custom_service_items']
        elif self.instance is not None:
            custom_items = self.instance.custom_service_items or []
        else:
            custom_items = []

        if 'service_items' in attrs:
            service_items = attrs['service_items']
        elif self.instance is not None:
            service_items = self.instance.service_items.all()
        else:
            service_items = []

        error = player_box_variant_error(
            service_type,
            line_items,
            [*service_items, *custom_items],
        )
        if error:
            raise serializers.ValidationError({'service_type': error})

        self._check_previous_contract(attrs)

        # Service-location deletions must be named (see _check_service_location_removals).
        remove_ids = attrs.get('remove_service_location_ids')
        replace = attrs.get('replace_service_locations', False)
        locations = attrs.get('service_locations')
        if self.instance is None:
            if remove_ids:
                raise serializers.ValidationError({
                    'remove_service_location_ids': 'A new contract has no service locations to remove.'
                })
        else:
            if replace and locations is None:
                raise serializers.ValidationError({
                    'replace_service_locations': (
                        'Full replacement needs the complete intended service_locations list.'
                    )
                })
            if locations is not None or remove_ids is not None:
                self._check_service_location_removals(
                    self.instance, locations or [], replace=replace, remove_ids=remove_ids or [],
                )
        return attrs

    def _check_previous_contract(self, attrs):
        """renewed_from is an earlier contract of the same company without another renewal, never this
        one or its own renewal.

        Checked only when the link, the company or the start date changes, so older records stay editable.
        """
        previous = attrs.get('renewed_from', getattr(self.instance, 'renewed_from', None))
        company = attrs.get('company', getattr(self.instance, 'company', None))
        if previous is None or company is None:
            return
        start = attrs.get('start_date', getattr(self.instance, 'start_date', None))
        same_link = (self.instance is not None and previous.pk == self.instance.renewed_from_id
                     and company.pk == self.instance.company_id)
        if same_link and start == self.instance.start_date:
            return
        if previous.company_id != company.pk:
            raise serializers.ValidationError({
                'renewed_from': 'The previous contract must belong to the same company.'})
        seen, earlier = set(), previous
        while self.instance is not None and earlier is not None and earlier.pk not in seen:
            if earlier.pk == self.instance.pk:
                raise serializers.ValidationError({
                    'renewed_from': 'A contract cannot be the renewal of itself or of its own renewal.'})
            seen.add(earlier.pk)
            earlier = earlier.renewed_from
        # Otherwise activating this contract would mark a later, running one Renewed and end its zones.
        if start and previous.start_date and previous.start_date >= start:
            raise serializers.ValidationError({'renewed_from': (
                f'{previous.contract_number} starts on {previous.start_date.isoformat()}, not before this contract '
                f'({start.isoformat()}), so it cannot be the previous contract.')})
        if same_link:
            return
        # An add-on is linked the same way but is not the renewal (as on the Renewals page).
        other = (Contract.objects.filter(renewed_from=previous, company=company)
                 .exclude(status='Cancelled').exclude(lifecycle_type='addon'))
        if self.instance is not None:
            other = other.exclude(pk=self.instance.pk)
        other = other.order_by('created_at').first()
        if other is not None:
            raise serializers.ValidationError({'renewed_from': (
                f'A renewal already exists for {previous.contract_number}: {other.contract_number} ({other.status}).')})

    def _calculate_tax_fields(self, validated_data):
        """Calculate amounts using the explicitly supplied or stored tax rate.

        Retain historical currency defaults only for a new contract without an
        instructed rate. Currency changes cannot overwrite an agreed tax rate.
        """
        from decimal import Decimal

        currency = validated_data.get('currency', getattr(self.instance, 'currency', 'USD'))
        value = validated_data.get('value', getattr(self.instance, 'value', Decimal('0')))
        if 'tax_rate' in validated_data:
            tax_rate = validated_data['tax_rate']
        elif self.instance is not None:
            tax_rate = self.instance.tax_rate
        else:
            tax_rate = Decimal('7.00') if currency == 'THB' else Decimal('0.00')

        # Calculate tax amount and total value
        tax_amount = (value * tax_rate / Decimal('100')).quantize(Decimal('0.01'))
        total_value = value + tax_amount

        validated_data['tax_rate'] = tax_rate
        validated_data['tax_amount'] = tax_amount
        validated_data['total_value'] = total_value

        return validated_data

    @transaction.atomic
    def create(self, validated_data):
        """Create contract with auto-generated contract number, tax calculation, and nested line items"""
        line_items_data = validated_data.pop('line_items', [])
        use_line_tax = 'tax_rate' not in validated_data and any('tax_rate' in item for item in line_items_data)
        service_locations_data = validated_data.pop('service_locations', [])
        validated_data.pop('replace_service_locations', None)
        if validated_data.pop('remove_service_location_ids', None):
            raise serializers.ValidationError({
                'remove_service_location_ids': 'A new contract has no service locations to remove.'
            })

        # DRAFT placeholder numbering is handled centrally by Contract.save()
        # (MAX-based — see models.py). Do NOT generate it here.
        # FIX 2026-06-02 (Lyra): removed the old COUNT-based generation that
        # bypassed the model's MAX-based logic and collided on gaps. With drafts
        # 0001-0007 present but gaps at 0004 (freed when minted real number),
        # count(6)+1 = 7 tried DRAFT-0007, which already existed (Pullman Hanoi)
        # → fleet-wide contract-create failure. Deferring to the model (which
        # uses MAX(existing)+1) is gap-safe. Real HK-CT/TH-CT number is still
        # assigned by the model when status → Sent.

        # Auto-calculate tax fields
        validated_data = self._calculate_tax_fields(validated_data)
        self._mark_live_on_activation(validated_data, was_active=False)

        contract = Contract.objects.create(**validated_data)
        for item_data in line_items_data:
            ContractLineItem.objects.create(contract=contract, **item_data)
        for loc_data in service_locations_data:
            loc_data.pop('id', None)
            loc_data.pop('contract', None)
            ContractServiceLocation.objects.create(contract=contract, **loc_data)

        # Auto-sum line items to contract.value
        if line_items_data:
            total = sum(item.line_total for item in contract.line_items.all())
            contract.value = total
            # Recalculate tax fields with updated value
            tax_data = {'value': contract.value, 'currency': contract.currency, 'tax_rate': contract.tax_rate}
            if use_line_tax:
                from crm_app.services.document_context import contract_line_tax_values
                tax_data = contract_line_tax_values(contract.line_items.all())
            else:
                tax_data = self._calculate_tax_fields(tax_data)
            contract.tax_rate = tax_data['tax_rate']
            contract.tax_amount = tax_data['tax_amount']
            contract.total_value = tax_data['total_value']
            contract.save()

        self._validate_service_location_pricing(contract)
        if contract.status == 'Active' and contract.renewed_from_id:
            self._close_renewed_predecessor(contract)
        return contract

    def _close_renewed_predecessor(self, contract):
        """Lifecycle choke point for REST and MCP writes: a renewal going Active
        closes its Active or Expired predecessor (same transaction, audited)."""
        from crm_app.services.contract_lifecycle import close_renewed_predecessor
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if user is None:
            # MCP tools build serializers without a request; use the caller
            # the agent gate resolved for this MCP request, if any.
            from crm_app.services import agent_gate
            user = agent_gate._current_user()
        self.lifecycle_result = close_renewed_predecessor(
            contract, user=user, source='contract_serializer',
        )
        return self.lifecycle_result

    @staticmethod
    def _mark_live_on_activation(validated_data, *, was_active):
        """Lifecycle rule: a contract that becomes Active is live (is_active=True),
        unless the same write sets is_active itself. Renewal Drafts are created
        with is_active=False (duplicate_for_renewal); this is where they go live."""
        if validated_data.get('status') == 'Active' and not was_active and 'is_active' not in validated_data:
            validated_data['is_active'] = True

    @transaction.atomic
    def update(self, instance, validated_data):
        """Update contract with tax recalculation and nested line items"""
        was_active = instance.status == 'Active'
        previous_renewed_from_id = instance.renewed_from_id
        self._mark_live_on_activation(validated_data, was_active=was_active)
        line_items_data = validated_data.pop('line_items', None)
        use_line_tax = 'tax_rate' not in validated_data and any('tax_rate' in item for item in (line_items_data or []))
        preserve_line_totals = False
        if line_items_data and 'tax_rate' not in validated_data and validated_data.get('value', instance.value) == instance.value:
            from collections import Counter
            from decimal import Decimal
            financial_fields = ('quantity', 'unit_price', 'discount_percentage', 'tax_rate')

            def financial_key(item):
                if isinstance(item, dict):
                    return tuple(Decimal(str(item.get(name, 1 if name == 'quantity' else 0))) for name in financial_fields)
                return tuple(getattr(item, name) for name in financial_fields)

            preserve_line_totals = (
                Counter(financial_key(item) for item in line_items_data)
                == Counter(financial_key(item) for item in instance.line_items.all())
            )
        service_locations_data = validated_data.pop('service_locations', None)
        replace_service_locations = validated_data.pop('replace_service_locations', False)
        remove_service_location_ids = validated_data.pop('remove_service_location_ids', None)
        if remove_service_location_ids is not None and service_locations_data is None:
            service_locations_data = []  # removal-only update: no rows created or changed
        if replace_service_locations and service_locations_data is None:
            raise serializers.ValidationError({
                'replace_service_locations': (
                    'Full replacement needs the complete intended service_locations list.'
                )
            })
        # Refuse an implicit deletion before anything is written.
        if service_locations_data is not None:
            self._check_service_location_removals(
                instance, service_locations_data,
                replace=replace_service_locations, remove_ids=remove_service_location_ids or [],
            )
        pricing_fields_changed = any(
            field in validated_data
            for field in (
                'value', 'currency', 'price_per_zone',
                'show_zone_pricing_detail', 'discount_percentage',
            )
        )

        # Check if value or currency changed
        value_changed = 'value' in validated_data
        currency_changed = 'currency' in validated_data

        if (value_changed and validated_data['value'] != instance.value) or 'tax_rate' in validated_data:
            # Use new values if provided, otherwise use existing
            if 'value' not in validated_data:
                validated_data['value'] = instance.value
            if 'currency' not in validated_data:
                validated_data['currency'] = instance.currency

            # Recalculate tax fields
            validated_data = self._calculate_tax_fields(validated_data)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if line_items_data is not None:
            instance.line_items.all().delete()
            for item_data in line_items_data:
                ContractLineItem.objects.create(contract=instance, **item_data)

            # Auto-sum line items to contract.value
            if line_items_data and not preserve_line_totals:
                total = sum(item.line_total for item in instance.line_items.all())
                instance.value = total
                # Recalculate tax fields with updated value
                tax_data = {'value': instance.value, 'currency': instance.currency, 'tax_rate': instance.tax_rate}
                if use_line_tax:
                    from crm_app.services.document_context import contract_line_tax_values
                    tax_data = contract_line_tax_values(instance.line_items.all())
                else:
                    tax_data = self._calculate_tax_fields(tax_data)
                instance.tax_rate = tax_data['tax_rate']
                instance.tax_amount = tax_data['tax_amount']
                instance.total_value = tax_data['total_value']
                instance.save()

        if service_locations_data is not None:
            self._upsert_service_locations(
                instance,
                service_locations_data,
                replace=replace_service_locations,
                remove_ids=remove_service_location_ids or [],
            )

        if (
            service_locations_data is not None
            or pricing_fields_changed
        ):
            self._validate_service_location_pricing(instance)

        # Fires when the contract becomes Active, or when an Active contract is
        # newly linked to a predecessor. Ordinary edits of an already-Active
        # contract leave legacy pairs to the close_renewed_predecessors backfill.
        if instance.status == 'Active' and instance.renewed_from_id and (
            not was_active or instance.renewed_from_id != previous_renewed_from_id
        ):
            self._close_renewed_predecessor(instance)

        return instance

    @staticmethod
    def _check_service_location_removals(contract, locations_data, *, replace, remove_ids):
        """Refuse any deletion the request did not name explicitly.

        A row is deleted only when its id is in remove_service_location_ids. In replace mode
        the list is the complete intended set, so an existing row that is neither in the list
        nor named for removal would be deleted implicitly; that is refused, and nothing is
        written (a form that rebuilt its list from nothing must not wipe saved rows).
        """
        existing = {str(pk) for pk in contract.service_locations.values_list('id', flat=True)}
        remove = {str(pk) for pk in remove_ids}
        foreign = sorted(remove - existing)
        if foreign:
            raise serializers.ValidationError({
                'remove_service_location_ids': (
                    f"{len(foreign)} id(s) are not service locations of this contract. "
                    "No rows were changed."
                )
            })
        submitted = {str(item['id']) for item in locations_data if item.get('id') is not None}
        both = sorted(remove & submitted)
        if both:
            raise serializers.ValidationError({
                'remove_service_location_ids': (
                    f"{len(both)} row(s) are both kept in service_locations and listed for removal. "
                    "No rows were changed."
                )
            })
        if replace:
            implicit = sorted(existing - submitted - remove)
            if implicit:
                raise serializers.ValidationError({
                    'service_locations': (
                        f"This replacement would delete {len(implicit)} existing service location(s) "
                        "that the request does not name for removal. No rows were changed. Include "
                        "them (by id) in service_locations to keep them, or list their ids in "
                        "remove_service_location_ids to delete them. If you are using the CRM "
                        "website, reload the page and try again."
                    )
                })

    def _upsert_service_locations(self, contract, locations_data, *, replace=False, remove_ids=()):
        """Apply ID-aware partial updates. Rows are deleted only when named in remove_ids."""

        existing = {
            str(location.id): location
            for location in contract.service_locations.all()
        }
        seen_ids = set()

        for index, raw_data in enumerate(locations_data):
            loc_data = dict(raw_data)
            loc_id = loc_data.pop('id', None)
            loc_data.pop('contract', None)

            if loc_id is not None:
                location = existing.get(str(loc_id))
                if location is None:
                    raise serializers.ValidationError({
                        'service_locations': {
                            index: {
                                'id': (
                                    "This service-location ID does not belong to the contract. "
                                    "No rows were changed."
                                )
                            }
                        }
                    })
                for attr, value in loc_data.items():
                    setattr(location, attr, value)
                location.save()
            else:
                matching_name = next(
                    (
                        location for location in existing.values()
                        if location.location_name == loc_data.get('location_name')
                    ),
                    None,
                )
                if matching_name is not None and not replace:
                    raise serializers.ValidationError({
                        'service_locations': {
                            index: {
                                'id': (
                                    "Existing service locations must be updated by ID. "
                                    f"Use id={matching_name.id} for {matching_name.location_name!r}."
                                )
                            }
                        }
                    })
                location = ContractServiceLocation.objects.create(
                    contract=contract,
                    **loc_data,
                )

            seen_ids.add(str(location.id))

        if remove_ids:
            contract.service_locations.filter(id__in=list(remove_ids)).exclude(id__in=seen_ids).delete()

    @staticmethod
    def _validate_service_location_pricing(contract):
        from crm_app.services.contract_service_locations import (
            pricing_mismatch_message,
            service_location_pricing_mismatch,
        )

        mismatch = service_location_pricing_mismatch(contract)
        if mismatch:
            raise serializers.ValidationError({
                'service_locations': pricing_mismatch_message(mismatch),
            })


class AuditLogSerializer(serializers.ModelSerializer):
    """Serializer for AuditLog model"""
    user_name = serializers.CharField(source='user.username', read_only=True)
    
    class Meta:
        model = AuditLog
        fields = [
            'id', 'user', 'user_name', 'action', 'model_name', 'record_id',
            'timestamp', 'ip_address', 'user_agent', 'changes', 'additional_data'
        ]
        read_only_fields = ['id', 'timestamp']


class LoginSerializer(serializers.Serializer):
    """Serializer for user authentication"""
    username = serializers.CharField()
    password = serializers.CharField(style={'input_type': 'password'})
    
    def validate(self, attrs):
        username = attrs.get('username')
        password = attrs.get('password')
        
        if username and password:
            user = authenticate(
                request=self.context.get('request'),
                username=username,
                password=password
            )
            
            if not user:
                raise serializers.ValidationError('Invalid credentials')
            
            if not user.is_active:
                raise serializers.ValidationError('User account is disabled')
            
            attrs['user'] = user
            return attrs
        else:
            raise serializers.ValidationError('Must include username and password')


class DashboardStatsSerializer(serializers.Serializer):
    """Serializer for dashboard statistics"""
    total_companies = serializers.IntegerField()
    active_opportunities = serializers.IntegerField()
    # Null when open deals are in more than one currency: read opportunities_value_by_currency.
    opportunities_value = serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True)
    active_contracts = serializers.IntegerField()
    contracts_value = serializers.DecimalField(max_digits=12, decimal_places=2)
    overdue_tasks = serializers.IntegerField()
    overdue_invoices = serializers.IntegerField()
    pending_renewals = serializers.IntegerField()

    # Sales funnel stats
    contacted_count = serializers.IntegerField()
    quotation_count = serializers.IntegerField()
    contract_count = serializers.IntegerField()
    won_count = serializers.IntegerField()
    lost_count = serializers.IntegerField()

    # Monthly stats
    monthly_revenue = serializers.DecimalField(max_digits=12, decimal_places=2)
    monthly_new_opportunities = serializers.IntegerField()
    monthly_closed_deals = serializers.IntegerField()

    # Enhanced stats for Business Health Snapshot
    win_rate = serializers.FloatField()
    previous_month_revenue = serializers.DecimalField(max_digits=12, decimal_places=2)
    previous_win_rate = serializers.FloatField()
    total_overdue_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    pending_renewal_value = serializers.DecimalField(max_digits=12, decimal_places=2)
    pipeline_stages = serializers.DictField()
    revenue_trend = serializers.ListField()

    # Revenue breakdown
    new_revenue = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)
    renewal_revenue = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)
    churned_revenue = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)
    churned_count = serializers.IntegerField(default=0)
    net_revenue = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)

    # The money totals above, per currency: [{'currency': 'THB', 'total': '108000.00'}, ...].
    # The fields above add every currency together and are kept as they are for existing readers.
    opportunities_value_by_currency = serializers.ListField(default=list)
    contracts_value_by_currency = serializers.ListField(default=list)
    monthly_revenue_by_currency = serializers.ListField(default=list)
    previous_month_revenue_by_currency = serializers.ListField(default=list)
    total_overdue_amount_by_currency = serializers.ListField(default=list)
    pending_renewal_value_by_currency = serializers.ListField(default=list)
    new_revenue_by_currency = serializers.ListField(default=list)
    renewal_revenue_by_currency = serializers.ListField(default=list)
    churned_revenue_by_currency = serializers.ListField(default=list)
    net_revenue_by_currency = serializers.ListField(default=list)


class BulkOperationSerializer(serializers.Serializer):
    """Serializer for bulk operations"""
    action = serializers.ChoiceField(choices=[
        ('delete', 'Delete'),
        ('update_status', 'Update Status'),
        ('assign', 'Assign'),
        ('export', 'Export'),
        ('activate', 'Activate'),
        ('deactivate', 'Deactivate'),
    ])
    ids = serializers.ListField(
        child=serializers.UUIDField(),
        min_length=1
    )
    data = serializers.JSONField(required=False, help_text="Additional data for the operation")

    def validate(self, attrs):
        action = attrs.get('action')
        data = attrs.get('data', {})

        # Validate required data for specific actions
        if action == 'update_status' and 'status' not in data:
            raise serializers.ValidationError('Status is required for update_status action')

        if action == 'assign' and 'assigned_to' not in data:
            raise serializers.ValidationError('assigned_to is required for assign action')

        return attrs


class QuoteLineItemSerializer(serializers.ModelSerializer):
    """Serializer for QuoteLineItem model"""
    # Explicitly define UUID fields to ensure proper serialization
    id = serializers.UUIDField(read_only=True)
    # Writable so an agent can create a line item standalone (MCP create_record) — was read_only,
    # which made standalone line-item creation impossible (self-audit 2026-07-02). Optional because
    # nested creation sets the parent explicitly.
    quote = serializers.PrimaryKeyRelatedField(queryset=Quote.objects.all(), required=False, allow_null=True)

    class Meta:
        model = QuoteLineItem
        fields = [
            'id', 'quote', 'product_service', 'description', 'quantity',
            'unit_price', 'unit_value', 'discount_percentage', 'tax_rate', 'line_total',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'line_total', 'created_at', 'updated_at']
        extra_kwargs = {
            'quote': {'required': False}  # Not required during nested creation
        }


class QuoteAttachmentSerializer(serializers.ModelSerializer):
    """Serializer for QuoteAttachment model"""
    # Explicitly define UUID fields to ensure proper serialization
    id = serializers.UUIDField(read_only=True)
    quote = serializers.PrimaryKeyRelatedField(read_only=True)
    uploaded_by = serializers.PrimaryKeyRelatedField(read_only=True)
    uploaded_by_name = serializers.CharField(source='uploaded_by.get_full_name', read_only=True)

    class Meta:
        model = QuoteAttachment
        fields = [
            'id', 'quote', 'name', 'file', 'size', 'uploaded_by',
            'uploaded_by_name', 'created_at'
        ]
        read_only_fields = ['id', 'quote', 'size', 'uploaded_by', 'created_at']


class QuoteActivitySerializer(serializers.ModelSerializer):
    """Serializer for QuoteActivity model"""
    # Explicitly define UUID fields to ensure proper serialization
    id = serializers.UUIDField(read_only=True)
    quote = serializers.PrimaryKeyRelatedField(read_only=True)
    user = serializers.PrimaryKeyRelatedField(read_only=True)
    user_name = serializers.CharField(source='user.get_full_name', read_only=True)

    class Meta:
        model = QuoteActivity
        fields = [
            'id', 'quote', 'user', 'user_name', 'activity_type',
            'description', 'created_at'
        ]
        read_only_fields = ['id', 'quote', 'user', 'created_at']


class QuoteSerializer(serializers.ModelSerializer):
    """Serializer for Quote model with nested line items and activities"""
    # Explicitly define UUID fields to ensure proper JSON serialization
    id = serializers.UUIDField(read_only=True)
    company = serializers.PrimaryKeyRelatedField(queryset=Company.objects.all())
    contact = serializers.PrimaryKeyRelatedField(queryset=Contact.objects.all(), allow_null=True, required=False)
    opportunity = serializers.PrimaryKeyRelatedField(queryset=Opportunity.objects.all(), allow_null=True, required=False)
    created_by = serializers.PrimaryKeyRelatedField(read_only=True)

    # Related names
    company_name = serializers.CharField(source='company.name', read_only=True)
    effective_billing_entity = serializers.ReadOnlyField()
    contact_name = serializers.CharField(source='contact.name', read_only=True)
    opportunity_name = serializers.CharField(source='opportunity.name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.get_full_name', read_only=True)

    # Computed fields
    is_expired = serializers.ReadOnlyField()
    days_until_expiry = serializers.ReadOnlyField()

    # Nested serializers
    line_items = QuoteLineItemSerializer(many=True, required=False)
    attachments = QuoteAttachmentSerializer(many=True, read_only=True)
    activities = QuoteActivitySerializer(many=True, read_only=True)

    class Meta:
        model = Quote
        fields = [
            'id', 'quote_number', 'company', 'company_name', 'contact', 'contact_name',
            'opportunity', 'opportunity_name', 'status', 'quote_type', 'contract_duration_months', 'valid_from', 'valid_until',
            'subtotal', 'tax_amount', 'discount_amount', 'total_value', 'currency', 'billing_entity', 'effective_billing_entity',
            'billing_frequency', 'payment_schedule',
            'terms_conditions', 'notes', 'is_expired', 'days_until_expiry',
            'sent_date', 'accepted_date', 'rejected_date', 'expired_date',
            'created_by', 'created_by_name', 'line_items', 'attachments', 'activities',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'is_expired', 'days_until_expiry', 'created_by', 'created_at', 'updated_at']

    def _recalculate_quote_totals(self, quote):
        """Recalculate quote subtotal and total from line items"""
        from decimal import Decimal
        # Query the stored lines: quote.line_items may be a list prefetched before they changed.
        items = QuoteLineItem.objects.filter(quote=quote)
        subtotal = sum((item.line_total for item in items), Decimal('0'))
        quote.subtotal = subtotal
        quote.total_value = subtotal - quote.discount_amount + quote.tax_amount
        quote.save(update_fields=['subtotal', 'total_value'])

    @transaction.atomic
    def create(self, validated_data):
        """Create quote with nested line items"""
        line_items_data = validated_data.pop('line_items', [])

        # Set created_by from request user
        request = self.context.get('request')
        if request and request.user.is_authenticated:
            validated_data['created_by'] = request.user

        quote = Quote.objects.create(**validated_data)

        # Create line items (pop any parent key so it can't clash with the explicit quote=quote)
        for item_data in line_items_data:
            item_data.pop('quote', None)
            QuoteLineItem.objects.create(quote=quote, **item_data)

        # Recalculate totals from line items
        if line_items_data:
            self._recalculate_quote_totals(quote)

        # Create activity log
        QuoteActivity.objects.create(
            quote=quote,
            user=request.user if request and request.user.is_authenticated else None,
            activity_type='Created',
            description=f'Quote {quote.quote_number} was created'
        )

        return quote

    @transaction.atomic
    def update(self, instance, validated_data):
        """Update quote and handle nested line items"""
        line_items_data = validated_data.pop('line_items', None)

        # Track status changes for activity log
        old_status = instance.status
        new_status = validated_data.get('status', old_status)

        # Update quote fields
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        # Update line items if provided
        if line_items_data is not None:
            # Forget lines the view prefetched, so the response and audit entry show the new ones
            getattr(instance, '_prefetched_objects_cache', {}).pop('line_items', None)

            # Delete existing line items
            instance.line_items.all().delete()

            # Create new line items (pop any parent key so it can't clash with quote=instance)
            for item_data in line_items_data:
                item_data.pop('quote', None)
                QuoteLineItem.objects.create(quote=instance, **item_data)

            # Recalculate totals from line items
            self._recalculate_quote_totals(instance)

        # Create activity log for status changes
        request = self.context.get('request')
        if old_status != new_status:
            QuoteActivity.objects.create(
                quote=instance,
                user=request.user if request and request.user.is_authenticated else None,
                activity_type=new_status,
                description=f'Quote status changed from {old_status} to {new_status}'
            )
        else:
            QuoteActivity.objects.create(
                quote=instance,
                user=request.user if request and request.user.is_authenticated else None,
                activity_type='Updated',
                description=f'Quote {instance.quote_number} was updated'
            )

        return instance


class CampaignRecipientSerializer(serializers.ModelSerializer):
    """Serializer for CampaignRecipient model"""
    contact_name = serializers.CharField(source='contact.name', read_only=True)
    contact_email = serializers.EmailField(source='contact.email', read_only=True)
    contact_company = serializers.CharField(source='contact.company.name', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = CampaignRecipient
        fields = [
            'id', 'campaign', 'contact', 'contact_name', 'contact_email',
            'contact_company', 'email_log', 'status', 'status_display',
            'sent_at', 'delivered_at', 'opened_at', 'clicked_at',
            'bounced_at', 'failed_at', 'error_message',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'contact_name', 'contact_email', 'contact_company',
            'status_display', 'sent_at', 'delivered_at', 'opened_at',
            'clicked_at', 'bounced_at', 'failed_at', 'created_at', 'updated_at'
        ]


class EmailCampaignSerializer(serializers.ModelSerializer):
    """Serializer for EmailCampaign model with analytics"""
    campaign_type_display = serializers.CharField(source='get_campaign_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    template_name = serializers.CharField(source='template.name', read_only=True, allow_null=True)
    open_rate = serializers.ReadOnlyField()
    click_rate = serializers.ReadOnlyField()
    bounce_rate = serializers.ReadOnlyField()
    recipients_count = serializers.SerializerMethodField()
    pending_count = serializers.SerializerMethodField()
    sent_count = serializers.SerializerMethodField()
    failed_count = serializers.SerializerMethodField()

    class Meta:
        model = EmailCampaign
        fields = [
            'id', 'name', 'campaign_type', 'campaign_type_display',
            'subject', 'template', 'template_name',
            'target_audience', 'audience_count', 'recipients_count',
            'scheduled_send_date', 'actual_send_date', 'status', 'status_display',
            'send_immediately', 'sender_email', 'reply_to_email',
            'total_sent', 'total_delivered', 'total_bounced',
            'total_opened', 'total_clicked', 'total_unsubscribed', 'total_complained',
            'open_rate', 'click_rate', 'bounce_rate',
            'pending_count', 'sent_count', 'failed_count',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'campaign_type_display', 'status_display', 'template_name',
            'actual_send_date', 'open_rate', 'click_rate', 'bounce_rate',
            'total_sent', 'total_delivered', 'total_bounced',
            'total_opened', 'total_clicked', 'total_unsubscribed', 'total_complained',
            'recipients_count', 'pending_count', 'sent_count', 'failed_count',
            'created_at', 'updated_at'
        ]

    def get_recipients_count(self, obj):
        """Get total number of recipients"""
        return obj.recipients.count()

    def get_pending_count(self, obj):
        """Get number of pending recipients"""
        return obj.recipients.filter(status='pending').count()

    def get_sent_count(self, obj):
        """Get number of sent recipients"""
        return obj.recipients.filter(status__in=['sent', 'delivered', 'opened', 'clicked']).count()

    def get_failed_count(self, obj):
        """Get number of failed/bounced recipients"""
        return obj.recipients.filter(status__in=['failed', 'bounced']).count()

    def validate_scheduled_send_date(self, value):
        """Ensure scheduled date is in the future"""
        if value and value < timezone.now():
            raise serializers.ValidationError(
                "Scheduled send date must be in the future."
            )
        return value

    def validate(self, data):
        """Validate campaign data"""
        # Template is optional - if not provided, campaign will use subject as body
        # This allows for simple, custom campaigns without needing pre-defined templates

        # If send_immediately is True, clear scheduled_send_date
        if data.get('send_immediately'):
            data['scheduled_send_date'] = None

        # If scheduled_send_date is provided, set send_immediately to False
        if data.get('scheduled_send_date'):
            data['send_immediately'] = False

        return data


class EmailCampaignDetailSerializer(EmailCampaignSerializer):
    """Detailed serializer for EmailCampaign with recipients"""
    recipients = CampaignRecipientSerializer(many=True, read_only=True)

    class Meta(EmailCampaignSerializer.Meta):
        fields = EmailCampaignSerializer.Meta.fields + ['recipients']


class EmailTemplateSerializer(serializers.ModelSerializer):
    """Serializer for EmailTemplate model with variable list"""
    template_type_display = serializers.CharField(source='get_template_type_display', read_only=True)
    language_display = serializers.CharField(source='get_language_display', read_only=True)
    variable_list = serializers.SerializerMethodField()
    campaigns_using = serializers.SerializerMethodField()

    class Meta:
        model = EmailTemplate
        fields = [
            'id', 'name', 'template_type', 'template_type_display',
            'language', 'language_display', 'subject', 'body_text', 'body_html',
            'is_active', 'department', 'notes', 'variable_list',
            'created_at', 'updated_at', 'campaigns_using'
        ]
        read_only_fields = ['id', 'body_text', 'created_at', 'updated_at']

    def get_campaigns_using(self, obj):
        """Return count of campaigns using this template"""
        return obj.campaigns.count()

    def get_variable_list(self, obj):
        """Return list of available variables for this template type"""
        # Common variables available to all templates
        common_vars = [
            {'name': 'company_name', 'description': 'Company name'},
            {'name': 'contact_name', 'description': 'Contact person name'},
            {'name': 'current_year', 'description': 'Current year'},
            {'name': 'unsubscribe_url', 'description': 'Unsubscribe link'},
        ]

        # Template-type specific variables
        type_vars_map = {
            # Renewal templates
            'renewal_30_days': [
                {'name': 'contract_number', 'description': 'Contract number'},
                {'name': 'end_date', 'description': 'Contract end date'},
                {'name': 'days_until_expiry', 'description': 'Days until contract expires'},
                {'name': 'monthly_value', 'description': 'Monthly contract value'},
            ],
            'renewal_14_days': [
                {'name': 'contract_number', 'description': 'Contract number'},
                {'name': 'end_date', 'description': 'Contract end date'},
                {'name': 'days_until_expiry', 'description': 'Days until contract expires'},
                {'name': 'monthly_value', 'description': 'Monthly contract value'},
            ],
            'renewal_7_days': [
                {'name': 'contract_number', 'description': 'Contract number'},
                {'name': 'end_date', 'description': 'Contract end date'},
                {'name': 'days_until_expiry', 'description': 'Days until contract expires'},
                {'name': 'monthly_value', 'description': 'Monthly contract value'},
            ],
            'renewal_urgent': [
                {'name': 'contract_number', 'description': 'Contract number'},
                {'name': 'end_date', 'description': 'Contract end date'},
                {'name': 'days_until_expiry', 'description': 'Days until contract expires'},
                {'name': 'monthly_value', 'description': 'Monthly contract value'},
            ],
            # Invoice templates
            'invoice_new': [
                {'name': 'invoice_number', 'description': 'Invoice number'},
                {'name': 'due_date', 'description': 'Payment due date'},
                {'name': 'total_amount', 'description': 'Total invoice amount'},
                {'name': 'payment_url', 'description': 'Payment link'},
            ],
            'payment_reminder_7_days': [
                {'name': 'invoice_number', 'description': 'Invoice number'},
                {'name': 'due_date', 'description': 'Payment due date'},
                {'name': 'total_amount', 'description': 'Total invoice amount'},
                {'name': 'payment_url', 'description': 'Payment link'},
                {'name': 'days_overdue', 'description': 'Days payment is overdue'},
            ],
            'payment_reminder_14_days': [
                {'name': 'invoice_number', 'description': 'Invoice number'},
                {'name': 'due_date', 'description': 'Payment due date'},
                {'name': 'total_amount', 'description': 'Total invoice amount'},
                {'name': 'payment_url', 'description': 'Payment link'},
                {'name': 'days_overdue', 'description': 'Days payment is overdue'},
            ],
            'payment_overdue': [
                {'name': 'invoice_number', 'description': 'Invoice number'},
                {'name': 'due_date', 'description': 'Payment due date'},
                {'name': 'total_amount', 'description': 'Total invoice amount'},
                {'name': 'payment_url', 'description': 'Payment link'},
                {'name': 'days_overdue', 'description': 'Days payment is overdue'},
            ],
            # Zone offline templates
            'zone_offline_48h': [
                {'name': 'zone_name', 'description': 'Zone name'},
                {'name': 'offline_duration', 'description': 'How long zone has been offline'},
                {'name': 'support_email', 'description': 'Support contact email'},
            ],
            'zone_offline_7d': [
                {'name': 'zone_name', 'description': 'Zone name'},
                {'name': 'offline_duration', 'description': 'How long zone has been offline'},
                {'name': 'support_email', 'description': 'Support contact email'},
            ],
            # General templates
            'welcome': [
                {'name': 'login_url', 'description': 'Login URL'},
            ],
            'contract_signed': [
                {'name': 'contract_number', 'description': 'Contract number'},
                {'name': 'start_date', 'description': 'Contract start date'},
            ],
        }

        # Get template-specific variables
        type_vars = type_vars_map.get(obj.template_type, [])

        # Return combined list
        return common_vars + type_vars

    def validate_template_type(self, value):
        """Validate that template_type is unique (enforced by model)"""
        # Check for uniqueness (excluding current instance if updating)
        query = EmailTemplate.objects.filter(template_type=value)

        if self.instance:
            query = query.exclude(pk=self.instance.pk)

        if query.exists():
            raise serializers.ValidationError(
                f"A template with type '{value}' already exists. Each template type can only have one template."
            )

        return value


class SequenceStepSerializer(serializers.ModelSerializer):
    """Serializer for SequenceStep model"""
    email_template_name = serializers.CharField(source='email_template.name', read_only=True)

    class Meta:
        model = SequenceStep
        fields = [
            'id', 'sequence', 'step_number', 'name',
            'email_template', 'email_template_name',
            'delay_days', 'is_active',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class EmailSequenceSerializer(serializers.ModelSerializer):
    """Serializer for EmailSequence model"""
    steps = SequenceStepSerializer(many=True, read_only=True)
    total_steps = serializers.IntegerField(source='get_total_steps', read_only=True)
    active_enrollments = serializers.IntegerField(source='get_active_enrollments', read_only=True)
    created_by_name = serializers.CharField(source='created_by.get_full_name', read_only=True)

    class Meta:
        model = EmailSequence
        fields = [
            'id', 'name', 'description', 'status',
            'sequence_type', 'trigger_days_before', 'is_system_default',
            'steps', 'total_steps', 'active_enrollments',
            'created_by', 'created_by_name',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_by', 'created_at', 'updated_at']


class SequenceStepExecutionSerializer(serializers.ModelSerializer):
    """Serializer for SequenceStepExecution model"""
    step_name = serializers.CharField(source='step.name', read_only=True)
    contact_email = serializers.CharField(source='enrollment.contact.email', read_only=True)

    class Meta:
        model = SequenceStepExecution
        fields = [
            'id', 'enrollment', 'step', 'step_name', 'contact_email',
            'scheduled_for', 'sent_at', 'email_log', 'status',
            'error_message', 'attempt_count',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class SequenceEnrollmentSerializer(serializers.ModelSerializer):
    """Serializer for SequenceEnrollment model"""
    sequence_name = serializers.CharField(source='sequence.name', read_only=True)
    contact_name = serializers.CharField(source='contact.get_full_name', read_only=True)
    contact_email = serializers.CharField(source='contact.email', read_only=True)
    company_name = serializers.CharField(source='company.name', read_only=True, allow_null=True)
    progress = serializers.CharField(source='get_progress', read_only=True)
    step_executions = SequenceStepExecutionSerializer(many=True, read_only=True)

    class Meta:
        model = SequenceEnrollment
        fields = [
            'id', 'sequence', 'sequence_name',
            'contact', 'contact_name', 'contact_email',
            'company', 'company_name',
            'enrolled_at', 'started_at', 'completed_at',
            'status', 'current_step_number', 'progress',
            'enrollment_source', 'trigger_entity_type', 'trigger_entity_id',
            'notes', 'step_executions',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'enrolled_at', 'started_at', 'completed_at', 'created_at', 'updated_at']


class CustomerSegmentSerializer(serializers.ModelSerializer):
    """Serializer for CustomerSegment model"""
    created_by_name = serializers.CharField(source='created_by.get_full_name', read_only=True, allow_null=True)
    member_preview = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()

    class Meta:
        model = CustomerSegment
        fields = [
            'id', 'name', 'description', 'segment_type', 'status',
            'filter_criteria', 'member_count', 'last_calculated_at',
            'created_by', 'created_by_name', 'tags',
            'last_used_at', 'times_used', 'member_preview', 'can_edit',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'member_count', 'last_calculated_at', 'last_used_at',
            'times_used', 'created_at', 'updated_at'
        ]

    def get_member_preview(self, obj):
        """Return preview of first 5 members"""
        try:
            preview = obj.preview_members(limit=5)
            return ContactSerializer(preview, many=True, context=self.context).data
        except Exception as e:
            return []

    def get_can_edit(self, obj):
        """Check if current user can edit this segment"""
        request = self.context.get('request')
        if not request or not request.user:
            return False
        return request.user.role == 'Admin' or request.user == obj.created_by

    def validate_filter_criteria(self, value):
        """Validate filter_criteria JSON structure"""
        if self.initial_data.get('segment_type') == 'dynamic':
            if not value:
                raise serializers.ValidationError("Filter criteria required for dynamic segments")

            # Validate structure
            if not isinstance(value, dict):
                raise serializers.ValidationError("Filter criteria must be a JSON object")

            if 'entity' not in value or value['entity'] not in ['company', 'contact']:
                raise serializers.ValidationError("Must specify entity: 'company' or 'contact'")

            if 'rules' not in value or not isinstance(value['rules'], list):
                raise serializers.ValidationError("Must include 'rules' array")

            # Validate each rule
            for rule in value['rules']:
                if not isinstance(rule, dict):
                    raise serializers.ValidationError("Each rule must be an object")
                if 'field' not in rule or 'operator' not in rule:
                    raise serializers.ValidationError("Each rule must have 'field' and 'operator'")

        return value

    def create(self, validated_data):
        """Auto-set created_by and calculate initial member count"""
        request = self.context.get('request')
        if request and request.user:
            validated_data['created_by'] = request.user

        segment = super().create(validated_data)

        # Calculate initial member count
        try:
            segment.update_member_count()
        except Exception as e:
            # Log error but don't fail creation
            print(f"Error calculating member count: {e}")

        return segment


# Support Ticket System Serializers
class TicketAttachmentSerializer(serializers.ModelSerializer):
    """Serializer for TicketAttachment model"""
    uploaded_by_name = serializers.CharField(source='uploaded_by.get_full_name', read_only=True)

    class Meta:
        model = TicketAttachment
        fields = [
            'id', 'ticket', 'file', 'name', 'size',
            'uploaded_by', 'uploaded_by_name', 'created_at'
        ]
        read_only_fields = ['id', 'uploaded_by_name', 'created_at']


class TicketCommentSerializer(serializers.ModelSerializer):
    """Serializer for TicketComment model"""
    author_name = serializers.CharField(source='author.get_full_name', read_only=True)
    author_role = serializers.CharField(source='author.role', read_only=True)

    class Meta:
        model = TicketComment
        fields = [
            'id', 'ticket', 'author', 'author_name', 'author_role',
            'text', 'is_internal', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'author', 'author_name', 'author_role', 'created_at', 'updated_at']

    def create(self, validated_data):
        """Auto-set author from request user"""
        request = self.context.get('request')
        if request and request.user.is_authenticated:
            validated_data['author'] = request.user
        return super().create(validated_data)


class TicketSerializer(serializers.ModelSerializer):
    """Serializer for Ticket model with nested comments and attachments"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    contact_name = serializers.CharField(source='contact.name', read_only=True, allow_null=True)
    zone_name = serializers.CharField(source='zone.name', read_only=True, allow_null=True, default=None)
    zone_platform = serializers.CharField(source='zone.platform', read_only=True, allow_null=True, default=None)
    assigned_to_name = serializers.CharField(source='assigned_to.get_full_name', read_only=True, allow_null=True)
    created_by_name = serializers.CharField(source='created_by.get_full_name', read_only=True, allow_null=True)

    # Computed fields
    first_response_time_hours = serializers.ReadOnlyField()
    resolution_time_hours = serializers.ReadOnlyField()
    is_overdue = serializers.ReadOnlyField()

    # Nested data
    comments = TicketCommentSerializer(many=True, read_only=True)
    attachments = TicketAttachmentSerializer(many=True, read_only=True)

    # Count fields
    comments_count = serializers.SerializerMethodField()
    internal_notes_count = serializers.SerializerMethodField()
    case = serializers.SerializerMethodField(help_text='Who holds it and why; null for a plain ticket')

    class Meta:
        model = Ticket
        fields = [
            'id', 'case', 'ticket_number', 'subject', 'description',
            'status', 'priority', 'category',
            'company', 'company_name', 'contact', 'contact_name',
            'zone', 'zone_name', 'zone_platform',
            'assigned_to', 'assigned_to_name', 'assigned_team',
            'created_by', 'created_by_name',
            'first_response_at', 'resolved_at', 'closed_at', 'due_date',
            'first_response_time_hours', 'resolution_time_hours', 'is_overdue',
            'tags', 'comments', 'attachments',
            'comments_count', 'internal_notes_count',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'ticket_number', 'company_name', 'contact_name',
            'assigned_to_name', 'created_by_name',
            'zone_name', 'zone_platform', 'first_response_at',
            'resolved_at', 'closed_at', 'first_response_time_hours',
            'resolution_time_hours', 'is_overdue', 'comments_count',
            'internal_notes_count', 'created_at', 'updated_at'
        ]

    def get_comments_count(self, obj):
        """Count public comments (exclude internal notes)"""
        if hasattr(obj, '_list_comments_count'):  # annotated by the ticket list
            return obj._list_comments_count
        return obj.comments.filter(is_internal=False).count()

    def get_internal_notes_count(self, obj):
        """Count internal notes"""
        if hasattr(obj, '_list_internal_notes_count'):  # annotated by the ticket list
            return obj._list_internal_notes_count
        return obj.comments.filter(is_internal=True).count()

    def to_representation(self, instance):
        """An agent gets no notes or files of a case it does not hold; the counts stay."""
        from case_routing.permissions import may_read_notes
        data = super().to_representation(instance)
        if not may_read_notes(self.context.get('request'), instance):
            data['comments'], data['attachments'] = [], []
        return data

    def get_case(self, obj):
        """The evidence comes with a single ticket only, never with a list."""
        from case_routing.serializers import case_of_ticket
        return case_of_ticket(obj, self.context.get('request'),
                              with_evidence=getattr(self.context.get('view'), 'detail', False) is True)

    def create(self, validated_data):
        """Auto-set created_by from request user"""
        request = self.context.get('request')
        if request and request.user.is_authenticated:
            validated_data['created_by'] = request.user
        return super().create(validated_data)


# ============================================================================
# Knowledge Base System Serializers
# ============================================================================

class KBCategorySerializer(serializers.ModelSerializer):
    """Serializer for KBCategory model with hierarchical support"""
    # Nested parent display
    parent_detail = serializers.SerializerMethodField()

    # Read-only computed fields
    article_count = serializers.ReadOnlyField()
    full_path = serializers.CharField(source='get_full_path', read_only=True)

    # Children categories (recursive, depth limited to 2)
    children = serializers.SerializerMethodField()

    class Meta:
        model = KBCategory
        fields = [
            'id', 'name', 'slug', 'description', 'parent', 'parent_detail',
            'icon', 'display_order', 'is_active', 'article_count',
            'full_path', 'children', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'slug', 'article_count', 'full_path', 'created_at', 'updated_at']

    def validate_name(self, value):
        """A new category needs a name that is not taken yet."""
        if self.instance is None:
            taken = KBCategory.objects.filter(name__iexact=value).first()
            if taken:
                raise serializers.ValidationError(
                    f'A category named "{taken.name}" already exists. Choose another name.')
        return value

    def create(self, validated_data):
        """Two people may create the same category at once: one of them gets the reason, not a server error.

        The slug is chosen first and the name checked after it. Whoever saved before the slug was chosen
        is found by name; whoever saves later holds the same slug, which the database accepts only once.
        """
        for attempts_left in (2, 1, 0):
            slug = KBCategory(name=validated_data['name']).free_slug()
            try:
                self.validate_name(validated_data['name'])
            except serializers.ValidationError as taken:
                raise serializers.ValidationError({'name': taken.detail})
            try:
                with transaction.atomic():
                    return super().create({**validated_data, 'slug': slug})
            except IntegrityError:
                if not attempts_left:
                    raise

    def get_parent_detail(self, obj):
        """Return nested parent category info"""
        if obj.parent:
            return {
                'id': obj.parent.id,
                'name': obj.parent.name,
                'slug': obj.parent.slug
            }
        return None

    def get_children(self, obj):
        """Return children categories (max depth 2 to avoid recursion issues)"""
        # Only include children if this is not already a nested call
        depth = self.context.get('depth', 0)
        if depth >= 2:
            return []

        children = obj.children.filter(is_active=True)
        # Pass incremented depth to prevent infinite recursion
        context = self.context.copy()
        context['depth'] = depth + 1
        return KBCategorySerializer(children, many=True, context=context).data


class KBTagSerializer(serializers.ModelSerializer):
    """Serializer for KBTag model"""
    article_count = serializers.ReadOnlyField()

    class Meta:
        model = KBTag
        fields = [
            'id', 'name', 'slug', 'color', 'article_count',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'slug', 'article_count', 'created_at', 'updated_at']


class KBArticleListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for KBArticle list views (better performance)"""
    category = serializers.SerializerMethodField()
    tags = KBTagSerializer(many=True, read_only=True)
    helpfulness_ratio = serializers.SerializerMethodField()

    class Meta:
        model = KBArticle
        fields = [
            'id', 'article_number', 'title', 'slug', 'excerpt',
            'category', 'tags', 'status', 'visibility', 'view_count',
            'helpful_count', 'not_helpful_count', 'helpfulness_ratio',
            'published_at', 'featured'
        ]
        read_only_fields = [
            'id', 'article_number', 'slug', 'view_count', 'helpful_count',
            'not_helpful_count', 'helpfulness_ratio', 'published_at'
        ]

    def get_category(self, obj):
        """Return minimal category info"""
        return {
            'id': str(obj.category.id),
            'name': obj.category.name,
            'slug': obj.category.slug
        }

    def get_helpfulness_ratio(self, obj):
        """Calculate helpfulness percentage"""
        return obj.get_helpfulness_ratio()


class KBArticleSerializer(serializers.ModelSerializer):
    """Full serializer for KBArticle model with all nested data"""
    # Nested reads
    category = KBCategorySerializer(read_only=True)
    tags = KBTagSerializer(many=True, read_only=True)
    author_detail = serializers.SerializerMethodField()

    # Write support
    category_id = serializers.PrimaryKeyRelatedField(
        queryset=KBCategory.objects.all(),
        write_only=True,
        source='category'
    )
    tag_ids = serializers.ListField(
        child=serializers.UUIDField(),
        write_only=True,
        required=False,
        allow_empty=True
    )

    # Read-only computed fields
    helpfulness_ratio = serializers.SerializerMethodField()
    related_articles = serializers.SerializerMethodField()
    attachments = serializers.SerializerMethodField()

    class Meta:
        model = KBArticle
        fields = [
            'id', 'article_number', 'title', 'slug', 'content', 'excerpt',
            'category', 'category_id', 'tags', 'tag_ids',
            'status', 'visibility', 'author', 'author_detail', 'featured',
            'view_count', 'helpful_count', 'not_helpful_count',
            'helpfulness_ratio', 'published_at', 'related_articles',
            'attachments', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'article_number', 'slug', 'view_count', 'helpful_count',
            'not_helpful_count', 'published_at', 'created_at', 'updated_at'
        ]

    def get_author_detail(self, obj):
        """Return author info"""
        if obj.author:
            return {
                'id': obj.author.id,
                'username': obj.author.username,
                'full_name': obj.author.get_full_name()
            }
        return None

    def get_helpfulness_ratio(self, obj):
        """Calculate helpfulness percentage"""
        return obj.get_helpfulness_ratio()

    def get_related_articles(self, obj):
        """Get related articles from relations"""
        related = obj.outgoing_relations.select_related('to_article').all()
        return [{
            'id': rel.to_article.id,
            'article_number': rel.to_article.article_number,
            'title': rel.to_article.title,
            'relation_type': rel.relation_type
        } for rel in related]

    def get_attachments(self, obj):
        """Get article attachments"""
        attachments = obj.attachments.all()
        return [{
            'id': att.id,
            'filename': att.filename,
            'file_size': att.file_size,
            'file_extension': att.get_file_extension(),
            'file_url': att.file.url if att.file else None,
            'uploaded_at': att.uploaded_at
        } for att in attachments]

    def validate_content(self, value):
        """Validate content length (minimum 100 chars)"""
        # Strip HTML tags for length check
        import re
        text = re.sub('<[^<]+?>', '', value)
        if len(text.strip()) < 100:
            raise serializers.ValidationError(
                "Article content must be at least 100 characters (excluding HTML tags)."
            )
        return value

    def validate(self, data):
        """Validate title uniqueness per category"""
        title = data.get('title')
        category = data.get('category')

        if title and category:
            # Check for duplicate title in same category
            query = KBArticle.objects.filter(title=title, category=category)

            # Exclude current instance if updating
            if self.instance:
                query = query.exclude(pk=self.instance.pk)

            if query.exists():
                raise serializers.ValidationError({
                    'title': f"An article with title '{title}' already exists in this category."
                })

        return data

    def create(self, validated_data):
        """Create article with author from request user and handle tags"""
        # Extract tag_ids if provided
        tag_ids = validated_data.pop('tag_ids', [])

        # Auto-set author from request user
        request = self.context.get('request')
        if request and request.user.is_authenticated and not validated_data.get('author'):
            validated_data['author'] = request.user

        # Create article
        article = KBArticle.objects.create(**validated_data)

        # Add tags
        if tag_ids:
            tags = KBTag.objects.filter(id__in=tag_ids)
            article.tags.set(tags)

        return article

    def update(self, instance, validated_data):
        """Update article and handle tags"""
        # Extract tag_ids if provided
        tag_ids = validated_data.pop('tag_ids', None)

        # Update article fields
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        # Update tags if provided
        if tag_ids is not None:
            tags = KBTag.objects.filter(id__in=tag_ids)
            instance.tags.set(tags)

        return instance


class KBArticleViewSerializer(serializers.ModelSerializer):
    """Serializer for KBArticleView model (analytics)"""
    article_detail = serializers.SerializerMethodField()
    user_detail = serializers.SerializerMethodField()

    class Meta:
        model = KBArticleView
        fields = [
            'id', 'article', 'article_detail', 'user', 'user_detail',
            'ip_address', 'session_id', 'viewed_at', 'created_at'
        ]
        read_only_fields = ['id', 'viewed_at', 'created_at']

    def get_article_detail(self, obj):
        """Return minimal article info"""
        return {
            'id': obj.article.id,
            'article_number': obj.article.article_number,
            'title': obj.article.title
        }

    def get_user_detail(self, obj):
        """Return user info"""
        if obj.user:
            return {
                'id': obj.user.id,
                'username': obj.user.username
            }
        return None


class KBArticleRatingSerializer(serializers.ModelSerializer):
    """Serializer for KBArticleRating model"""
    article_detail = serializers.SerializerMethodField()
    user_detail = serializers.SerializerMethodField()

    class Meta:
        model = KBArticleRating
        fields = [
            'id', 'article', 'article_detail', 'user', 'user_detail',
            'is_helpful', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_article_detail(self, obj):
        """Return minimal article info"""
        return {
            'id': obj.article.id,
            'article_number': obj.article.article_number,
            'title': obj.article.title
        }

    def get_user_detail(self, obj):
        """Return user info"""
        if obj.user:
            return {
                'id': obj.user.id,
                'username': obj.user.username
            }
        return None

    def validate(self, data):
        """Validate: One vote per user per article"""
        article = data.get('article')
        user = data.get('user')

        if article and user:
            # Check for existing rating
            query = KBArticleRating.objects.filter(article=article, user=user)

            # Exclude current instance if updating
            if self.instance:
                query = query.exclude(pk=self.instance.pk)

            if query.exists():
                raise serializers.ValidationError(
                    "You have already rated this article. Please update your existing rating instead."
                )

        return data


class KBArticleRelationSerializer(serializers.ModelSerializer):
    """Serializer for KBArticleRelation model"""
    from_article_detail = serializers.SerializerMethodField()
    to_article_detail = serializers.SerializerMethodField()

    class Meta:
        model = KBArticleRelation
        fields = [
            'id', 'from_article', 'from_article_detail',
            'to_article', 'to_article_detail', 'relation_type',
            'display_order', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_from_article_detail(self, obj):
        """Return minimal from_article info"""
        return {
            'id': obj.from_article.id,
            'article_number': obj.from_article.article_number,
            'title': obj.from_article.title
        }

    def get_to_article_detail(self, obj):
        """Return minimal to_article info"""
        return {
            'id': obj.to_article.id,
            'article_number': obj.to_article.article_number,
            'title': obj.to_article.title
        }

    def validate(self, data):
        """Validate: Cannot relate article to itself"""
        from_article = data.get('from_article')
        to_article = data.get('to_article')

        if from_article and to_article and from_article == to_article:
            raise serializers.ValidationError(
                "Cannot relate an article to itself."
            )

        return data


class KBArticleAttachmentSerializer(serializers.ModelSerializer):
    """Serializer for KBArticleAttachment model"""
    article_detail = serializers.SerializerMethodField()
    uploaded_by_detail = serializers.SerializerMethodField()
    file_extension = serializers.CharField(source='get_file_extension', read_only=True)

    class Meta:
        model = KBArticleAttachment
        fields = [
            'id', 'article', 'article_detail', 'file', 'filename',
            'file_size', 'file_extension', 'uploaded_by', 'uploaded_by_detail',
            'uploaded_at', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'filename', 'file_size', 'file_extension',
            'uploaded_at', 'created_at', 'updated_at'
        ]

    def get_article_detail(self, obj):
        """Return minimal article info"""
        return {
            'id': obj.article.id,
            'article_number': obj.article.article_number,
            'title': obj.article.title
        }

    def get_uploaded_by_detail(self, obj):
        """Return user info"""
        if obj.uploaded_by:
            return {
                'id': obj.uploaded_by.id,
                'username': obj.uploaded_by.username
            }
        return None

    def create(self, validated_data):
        """Auto-set uploaded_by from request user"""
        request = self.context.get('request')
        if request and request.user.is_authenticated and not validated_data.get('uploaded_by'):
            validated_data['uploaded_by'] = request.user
        return super().create(validated_data)


class TicketKBArticleSerializer(serializers.ModelSerializer):
    """Serializer for TicketKBArticle link model"""
    ticket_detail = serializers.SerializerMethodField()
    article_detail = serializers.SerializerMethodField()
    linked_by_detail = serializers.SerializerMethodField()

    class Meta:
        model = TicketKBArticle
        fields = [
            'id', 'ticket', 'ticket_detail', 'article', 'article_detail',
            'linked_by', 'linked_by_detail', 'linked_at', 'is_helpful',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'linked_at', 'created_at', 'updated_at']

    def get_ticket_detail(self, obj):
        """Return minimal ticket info"""
        return {
            'id': obj.ticket.id,
            'ticket_number': obj.ticket.ticket_number,
            'subject': obj.ticket.subject
        }

    def get_article_detail(self, obj):
        """Return minimal article info"""
        return {
            'id': obj.article.id,
            'article_number': obj.article.article_number,
            'title': obj.article.title
        }

    def get_linked_by_detail(self, obj):
        """Return user info"""
        if obj.linked_by:
            return {
                'id': obj.linked_by.id,
                'username': obj.linked_by.username
            }
        return None

    def create(self, validated_data):
        """Auto-set linked_by from request user"""
        request = self.context.get('request')
        if request and request.user.is_authenticated and not validated_data.get('linked_by'):
            validated_data['linked_by'] = request.user
        return super().create(validated_data)


class StaticDocumentSerializer(serializers.ModelSerializer):
    """Serializer for StaticDocument model (standard T&Cs, etc.)"""
    document_type_display = serializers.CharField(source='get_document_type_display', read_only=True)
    file_url = serializers.SerializerMethodField()

    class Meta:
        model = StaticDocument
        fields = [
            'id', 'name', 'document_type', 'document_type_display',
            'file', 'file_url', 'version', 'effective_date', 'description',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_file_url(self, obj):
        """Return the file URL if file exists"""
        if obj.file:
            request = self.context.get('request')
            if request:
                return request.build_absolute_uri(obj.file.url)
            return obj.file.url
        return None


# ============================================================================
# Contract Content Management Serializers (Part 2 - remaining serializers)
# ============================================================================

class ContractTemplateSerializer(serializers.ModelSerializer):
    """Serializer for ContractTemplate model"""
    pdf_format_display = serializers.CharField(source='get_pdf_format_display', read_only=True)

    class Meta:
        model = ContractTemplate
        fields = ['id', 'name', 'template_type', 'content', 'pdf_format', 'pdf_format_display', 'is_default', 'is_active', 'version', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']


class CorporatePdfTemplateSerializer(serializers.ModelSerializer):
    """Serializer for CorporatePdfTemplate model"""
    company_name = serializers.CharField(source='company.name', read_only=True)

    class Meta:
        model = CorporatePdfTemplate
        fields = ['id', 'name', 'company', 'company_name', 'template_format',
                  'include_exhibit_d', 'include_attachment_a', 'header_text',
                  'legal_terms', 'warranty_text', 'use_corporate_branding',
                  'corporate_logo', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']


# ============================================================================
# Equipment Management Serializers - REMOVED (replaced by simpler Device model)
# ============================================================================


# ============================================================================
# Settings Serializers
# ============================================================================

class SeasonalTriggerDateSerializer(serializers.ModelSerializer):
    """Serializer for SeasonalTriggerDate model - Variable holiday dates"""
    holiday_type_display = serializers.CharField(source='get_holiday_type_display', read_only=True)
    updated_by_name = serializers.CharField(source='updated_by.get_full_name', read_only=True, default='')

    class Meta:
        model = SeasonalTriggerDate
        fields = [
            'id', 'holiday_type', 'holiday_type_display', 'year',
            'trigger_date', 'holiday_date', 'notes',
            'updated_by', 'updated_by_name', 'updated_at', 'created_at'
        ]
        read_only_fields = ['id', 'updated_by', 'updated_at', 'created_at']


# ============================================================================
# Revenue Dashboard Serializers
# ============================================================================

class MonthlyRevenueSnapshotSerializer(serializers.ModelSerializer):
    """Serializer for MonthlyRevenueSnapshot model"""
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    currency_display = serializers.CharField(source='get_currency_display', read_only=True)
    billing_entity_display = serializers.CharField(source='get_billing_entity_display', read_only=True)

    class Meta:
        model = MonthlyRevenueSnapshot
        fields = [
            'id', 'year', 'month', 'category', 'category_display',
            'currency', 'currency_display', 'billing_entity', 'billing_entity_display',
            'contract_count', 'contracted_value', 'cash_received',
            'is_manually_overridden', 'override_reason', 'notes',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class MonthlyRevenueTargetSerializer(serializers.ModelSerializer):
    """Serializer for MonthlyRevenueTarget model"""
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    currency_display = serializers.CharField(source='get_currency_display', read_only=True)
    billing_entity_display = serializers.CharField(source='get_billing_entity_display', read_only=True)
    created_by_name = serializers.CharField(source='created_by.get_full_name', read_only=True, default='')

    class Meta:
        model = MonthlyRevenueTarget
        fields = [
            'id', 'year', 'month', 'category', 'category_display',
            'currency', 'currency_display', 'billing_entity', 'billing_entity_display',
            'target_contract_count', 'target_revenue', 'target_cash_flow',
            'notes', 'created_by', 'created_by_name',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_by', 'created_at', 'updated_at']


class ContractRevenueEventSerializer(serializers.ModelSerializer):
    """Serializer for ContractRevenueEvent model"""
    event_type_display = serializers.CharField(source='get_event_type_display', read_only=True)
    contract_number = serializers.CharField(source='contract.contract_number', read_only=True)
    company_name = serializers.CharField(source='contract.company.name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.get_full_name', read_only=True, default='')

    class Meta:
        model = ContractRevenueEvent
        fields = [
            'id', 'contract', 'contract_number', 'company_name',
            'event_type', 'event_type_display', 'event_date',
            'contract_value_change', 'monthly_value_change', 'zone_count_change',
            'expected_payment_date', 'actual_payment_date', 'payment_amount',
            'notes', 'created_by', 'created_by_name',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_by', 'created_at', 'updated_at']


class RevenueMonthlyDataSerializer(serializers.Serializer):
    """
    Serializer for aggregated monthly revenue data.
    Used for the revenue grid view showing new/renewal/addon/churn by month.
    """
    month = serializers.IntegerField(min_value=1, max_value=12)
    new = serializers.DictField(child=serializers.DecimalField(max_digits=15, decimal_places=2), required=False)
    renewal = serializers.DictField(child=serializers.DecimalField(max_digits=15, decimal_places=2), required=False)
    addon = serializers.DictField(child=serializers.DecimalField(max_digits=15, decimal_places=2), required=False)
    churn = serializers.DictField(child=serializers.DecimalField(max_digits=15, decimal_places=2), required=False)


# =============================================================================
# EXPENSE & ACCOUNTS PAYABLE SERIALIZERS (Finance Module - Phase 3)
# =============================================================================

class VendorSerializer(serializers.ModelSerializer):
    """Serializer for Vendor model"""
    billing_entity_display = serializers.CharField(source='get_billing_entity_display', read_only=True)
    payment_terms_display = serializers.CharField(source='get_payment_terms_display', read_only=True)

    class Meta:
        model = Vendor
        fields = [
            'id', 'name', 'legal_name', 'tax_id',
            'contact_name', 'email', 'phone', 'website',
            'address', 'city', 'country',
            'payment_terms', 'payment_terms_display',
            'default_currency',
            'bank_name', 'bank_account_number', 'bank_account_name',
            'is_active', 'notes',
            'billing_entity', 'billing_entity_display',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class ExpenseCategorySerializer(serializers.ModelSerializer):
    """Serializer for ExpenseCategory model"""
    category_type_display = serializers.CharField(source='get_category_type_display', read_only=True)
    full_path = serializers.CharField(read_only=True)
    parent_category_name = serializers.CharField(source='parent_category.name', read_only=True, default='')
    subcategories = serializers.SerializerMethodField()

    class Meta:
        model = ExpenseCategory
        fields = [
            'id', 'name', 'description',
            'category_type', 'category_type_display',
            'parent_category', 'parent_category_name', 'full_path',
            'is_depreciable', 'useful_life_months', 'depreciation_rate',
            'sort_order', 'is_active',
            'subcategories',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_subcategories(self, obj):
        """Get list of child category IDs"""
        return list(obj.subcategories.values_list('id', flat=True))


class RecurringExpenseSerializer(serializers.ModelSerializer):
    """Serializer for RecurringExpense model"""
    category_name = serializers.CharField(source='category.name', read_only=True)
    category_full_path = serializers.CharField(source='category.full_path', read_only=True)
    vendor_name = serializers.CharField(source='vendor.name', read_only=True, default='')
    billing_entity_display = serializers.CharField(source='get_billing_entity_display', read_only=True)

    class Meta:
        model = RecurringExpense
        fields = [
            'id', 'name',
            'category', 'category_name', 'category_full_path',
            'vendor', 'vendor_name',
            'amount', 'currency',
            'billing_entity', 'billing_entity_display',
            'start_date', 'end_date', 'payment_day',
            'is_active', 'notes',
            'last_generated_month',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'last_generated_month', 'created_at', 'updated_at']


class ExpenseEntrySerializer(serializers.ModelSerializer):
    """Serializer for ExpenseEntry model"""
    category_name = serializers.CharField(source='category.name', read_only=True)
    category_full_path = serializers.CharField(source='category.full_path', read_only=True)
    category_type = serializers.CharField(source='category.category_type', read_only=True)
    vendor_name = serializers.CharField(source='vendor.name', read_only=True, default='')
    billing_entity_display = serializers.CharField(source='get_billing_entity_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    payment_method_display = serializers.CharField(source='get_payment_method_display', read_only=True, default='')
    approved_by_name = serializers.CharField(source='approved_by.get_full_name', read_only=True, default='')
    created_by_name = serializers.CharField(source='created_by.get_full_name', read_only=True, default='')
    total_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    is_overdue = serializers.BooleanField(read_only=True)
    days_overdue = serializers.IntegerField(read_only=True)

    class Meta:
        model = ExpenseEntry
        fields = [
            'id', 'description',
            'category', 'category_name', 'category_full_path', 'category_type',
            'vendor', 'vendor_name',
            'recurring_expense',
            'amount', 'currency', 'tax_amount', 'is_tax_inclusive', 'total_amount',
            'billing_entity', 'billing_entity_display',
            'expense_date', 'due_date', 'payment_date',
            'vendor_invoice_number', 'vendor_invoice_date',
            'status', 'status_display',
            'payment_method', 'payment_method_display', 'payment_reference',
            'approved_by', 'approved_by_name', 'approved_at',
            'receipt_file',
            'notes',
            'created_by', 'created_by_name',
            'is_overdue', 'days_overdue',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'approved_by', 'approved_at', 'created_by', 'created_at', 'updated_at']


class ExpenseEntryCreateSerializer(serializers.ModelSerializer):
    """Simplified serializer for creating expense entries"""

    class Meta:
        model = ExpenseEntry
        fields = [
            'description', 'category', 'vendor', 'recurring_expense',
            'amount', 'currency', 'tax_amount', 'is_tax_inclusive',
            'billing_entity',
            'expense_date', 'due_date',
            'vendor_invoice_number', 'vendor_invoice_date',
            'status', 'payment_method', 'payment_reference',
            'notes'
        ]

    def create(self, validated_data):
        """Create expense entry with current user as creator"""
        request = self.context.get('request')
        if request and hasattr(request, 'user'):
            validated_data['created_by'] = request.user
        return super().create(validated_data)


class EmailLogSerializer(serializers.ModelSerializer):
    """Read-only serializer for email delivery tracking"""
    company_name = serializers.CharField(source='company.name', read_only=True, default=None)
    contact_name = serializers.CharField(source='contact.name', read_only=True, default=None)
    email_type_display = serializers.CharField(source='get_email_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = EmailLog
        fields = [
            'id', 'from_email', 'to_email', 'cc_emails', 'subject',
            'status', 'status_display', 'email_type', 'email_type_display',
            'sent_at', 'opened_at', 'clicked_at', 'error_message',
            'company', 'company_name', 'contact', 'contact_name',
            'contract', 'invoice', 'quote', 'message_id',
            'created_at',
        ]
        read_only_fields = fields


# ============================================================
# Sales Automation Serializers
# ============================================================

class ProspectSequenceStepSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProspectSequenceStep
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']


class ProspectSequenceSerializer(serializers.ModelSerializer):
    steps = ProspectSequenceStepSerializer(many=True, read_only=True)
    step_count = serializers.IntegerField(read_only=True)
    active_enrollments = serializers.SerializerMethodField()

    class Meta:
        model = ProspectSequence
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_active_enrollments(self, obj):
        return obj.enrollments.filter(status='active').count()


class ProspectStepExecutionSerializer(serializers.ModelSerializer):
    step_number = serializers.IntegerField(source='step.step_number', read_only=True)
    action_type = serializers.CharField(source='step.action_type', read_only=True)
    has_ai_draft = serializers.SerializerMethodField()

    class Meta:
        model = ProspectStepExecution
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_has_ai_draft(self, obj):
        return hasattr(obj, 'ai_draft')


class ProspectEnrollmentSerializer(serializers.ModelSerializer):
    sequence_name = serializers.CharField(source='sequence.name', read_only=True)
    opportunity_name = serializers.CharField(source='opportunity.name', read_only=True)
    contact_name = serializers.CharField(source='contact.name', read_only=True)
    contact_email = serializers.CharField(source='contact.email', read_only=True)
    company_name = serializers.CharField(source='opportunity.company.name', read_only=True)
    total_steps = serializers.SerializerMethodField()
    step_executions = ProspectStepExecutionSerializer(source='executions', many=True, read_only=True)

    class Meta:
        model = ProspectEnrollment
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at', 'enrolled_at']

    def get_total_steps(self, obj):
        return obj.sequence.steps.count()


class ProspectReplySerializer(serializers.ModelSerializer):
    enrollment_id = serializers.UUIDField(source='enrollment.id', read_only=True)
    sequence_name = serializers.CharField(source='enrollment.sequence.name', read_only=True)
    contact_name = serializers.SerializerMethodField()
    company_name = serializers.SerializerMethodField()
    opportunity_id = serializers.UUIDField(source='enrollment.opportunity.id', read_only=True)

    class Meta:
        model = ProspectReply
        fields = [
            'id', 'enrollment_id', 'sequence_name', 'contact_name', 'company_name',
            'opportunity_id', 'imap_message_id', 'from_email', 'subject', 'body_text',
            'received_at', 'classification', 'classification_confidence',
            'classification_method', 'enrollment_paused', 'stage_updated',
            'needs_human_review', 'created_at',
        ]
        read_only_fields = fields

    def get_contact_name(self, obj):
        contact = obj.enrollment.contact
        return f"{contact.first_name} {contact.last_name}" if contact else ''

    def get_company_name(self, obj):
        company = obj.enrollment.opportunity.company
        return company.name if company else ''


class AIEmailDraftSerializer(serializers.ModelSerializer):
    execution_id = serializers.UUIDField(source='execution.id', read_only=True)
    opportunity_name = serializers.SerializerMethodField()
    contact_name = serializers.SerializerMethodField()
    contact_email = serializers.SerializerMethodField()
    company_name = serializers.SerializerMethodField()
    sequence_name = serializers.SerializerMethodField()
    step_number = serializers.SerializerMethodField()
    reviewer_name = serializers.CharField(source='reviewer.get_full_name', read_only=True, allow_null=True)
    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = AIEmailDraft
        fields = '__all__'
        # The status moves only through approve, edit_and_approve and reject: they decide what is sent.
        read_only_fields = ['id', 'status', 'created_at', 'updated_at']

    def get_opportunity_name(self, obj):
        return obj.execution.enrollment.opportunity.name

    def get_contact_name(self, obj):
        return obj.execution.enrollment.contact.name

    def get_contact_email(self, obj):
        return obj.execution.enrollment.contact.email

    def get_company_name(self, obj):
        return obj.execution.enrollment.opportunity.company.name

    def get_sequence_name(self, obj):
        return obj.execution.enrollment.sequence.name

    def get_step_number(self, obj):
        return obj.execution.step.step_number


class ResearchLeadSerializer(serializers.ModelSerializer):
    """Read-only view of a proposed lead; review happens through the approve/reject actions."""

    segment_display = serializers.CharField(source='get_segment_display', read_only=True)
    suggested_product_display = serializers.CharField(source='get_suggested_product_display', read_only=True)
    matched_company_name = serializers.CharField(source='matched_company.name', read_only=True, default=None)
    opportunity_name = serializers.CharField(source='opportunity.name', read_only=True, default=None)
    reviewed_by_name = serializers.SerializerMethodField()
    contact_overlap = serializers.SerializerMethodField()
    gmail_domains = serializers.SerializerMethodField()

    class Meta:
        model = ResearchLead
        fields = [
            'id', 'run', 'status', 'venue_name', 'brand_or_group', 'segment', 'segment_display',
            'country', 'city', 'opening_timeframe', 'signal', 'source_urls', 'website',
            'estimated_zones', 'suggested_product', 'suggested_product_display', 'fit_reason',
            'decision_maker_name', 'decision_maker_title', 'contact_email', 'personal_hook',
            'score', 'matched_company', 'matched_company_name', 'opportunity', 'opportunity_name',
            'reviewed_by', 'reviewed_by_name', 'reviewed_at', 'rejection_reason',
            'contact_overlap', 'gmail_domains', 'submitted_via', 'email_subject', 'email_body_html',
            'outreach_status', 'outreach_at', 'gmail_message_id', 'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_contact_overlap(self, obj):
        # Checked live, so a lead stored before someone emailed the company still warns.
        if obj.status != 'new':
            return ''
        from crm_app.services.lead_research_service import contact_overlap
        return contact_overlap(obj.contact_email, obj.website, names=(obj.venue_name, obj.brand_or_group))

    def get_gmail_domains(self, obj):
        from crm_app.services.lead_research_service import lead_domains
        return sorted(lead_domains(obj.contact_email, obj.website))

    def get_reviewed_by_name(self, obj):
        if not obj.reviewed_by:
            return None
        return obj.reviewed_by.get_full_name() or obj.reviewed_by.username


class LeadResearchRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = LeadResearchRun
        fields = [
            'id', 'status', 'segments', 'countries', 'model', 'leads_proposed', 'leads_saved',
            'duplicates_skipped', 'web_searches', 'input_tokens', 'output_tokens',
            'finished_at', 'error_message', 'created_at',
        ]
        read_only_fields = fields
