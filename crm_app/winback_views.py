"""Win-back API: churned customers, Claude drafts, approval, feedback and insights.

Everything needs the Sales or Admin role. Two ways to draft (``WINBACK_DRAFTER``):
- ``session`` (default): a scheduled Claude session on Norbert's Mac reads ``queue``,
  researches and writes each draft and hands it in with ``submit_draft``. A person
  approves it on the website (``approve_for_gmail``); the session then puts it in
  Gmail drafts and reports back with ``record_outreach``. Norbert sends from Gmail.
- ``api``: the CRM calls Claude itself (``draft``, ``research``, insights ``generate``).

Agents (an API token whose agent policy may create 'winbackcandidate') may only scan,
read the queue, hand in drafts, report Gmail drafts, sends and replies, and hand in
an insights report. Approving, sending, skipping and every other change need a person
signed in to the website, so no automation can email a customer on its own.
"""
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import mixins, permissions, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import ChurnInsightReport, WinBackCandidate
from .permissions import IsSalesOrAdmin, PersonSignedInToWebsite
from .request_policy import agent_may_write, is_website_person
from .services import winback_service
from .services.winback_service import WinBackError

PRODUCTS = ('all', 'beatbreeze', 'soundtrack', 'other')


class WinBackCandidateSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_industry = serializers.CharField(source='company.industry', read_only=True)
    company_country = serializers.CharField(source='company.country', read_only=True)
    contact_name = serializers.CharField(source='contact.name', read_only=True, default='')
    contact_email = serializers.CharField(source='contact.email', read_only=True, default='')
    contract_number = serializers.CharField(source='churned_contract.contract_number', read_only=True, default='')
    reviewer_name = serializers.SerializerMethodField()
    product_display = serializers.CharField(source='get_product_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    churn_reason_display = serializers.CharField(source='get_churn_reason_display', read_only=True)

    class Meta:
        model = WinBackCandidate
        fields = [
            'id', 'company', 'company_name', 'company_industry', 'company_country',
            'contact', 'contact_name', 'contact_email', 'churned_contract', 'contract_number',
            'product', 'product_display', 'churned_on', 'churn_signal', 'zones', 'annual_value', 'currency',
            'status', 'status_display', 'draft_instructions', 'draft_requested_at', 'gmail_draft_at',
            'outreach_message_id', 'research_brief', 'research_sources', 'researched_at',
            'offer', 'pitch_angle', 'quality_flags', 'draft_subject', 'draft_body_html', 'personalisation_notes',
            'drafted_at', 'ai_model', 'final_subject', 'final_body_html', 'reviewer', 'reviewer_name',
            'reviewed_at', 'sent_at', 'send_error', 'feedback_text', 'feedback_source', 'feedback_received_at',
            'churn_reason', 'churn_reason_display', 'churn_reason_detail', 'sentiment', 'win_back_likelihood',
            'suggested_next_step', 'outcome_notes', 'closed_at', 'created_at', 'updated_at',
        ]
        read_only_fields = [f for f in fields if f not in ('contact', 'outcome_notes')]

    def get_reviewer_name(self, obj):
        return obj.reviewer.get_full_name() or obj.reviewer.username if obj.reviewer else ''

    def validate_contact(self, contact):
        if contact is not None and contact.company_id != self.instance.company_id:
            raise serializers.ValidationError('The contact must belong to the same company.')
        return contact

    def update(self, instance, validated_data):
        instance = super().update(instance, validated_data)
        if 'contact' in validated_data and instance.status in ('identified', 'needs_contact'):
            instance.status = 'identified' if instance.contact_id else 'needs_contact'
            instance.save(update_fields=['status', 'updated_at'])
        return instance


class ChurnInsightReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChurnInsightReport
        fields = [
            'id', 'window_days', 'product', 'candidate_count', 'feedback_count', 'reason_counts',
            'stats', 'summary', 'plan_markdown', 'ai_model', 'created_at',
        ]
        read_only_fields = fields


class PersonOnWebsiteForWrites(permissions.BasePermission):
    """Reads pass; any other request needs a person signed in to the website."""

    message = {'error': 'This needs a person signed in to the CRM website, not an API token or agent.',
               'code': 'not_for_agents'}

    def has_permission(self, request, view):
        return request.method in permissions.SAFE_METHODS or is_website_person(request)


class WinBackSessionAccess(permissions.BasePermission):
    """A person on the website, or an agent whose policy lets it create 'winbackcandidate'."""

    message = {'error': 'Only a person on the CRM website or the win-back session may do this.',
               'code': 'not_for_this_token'}

    def has_permission(self, request, view):
        if is_website_person(request):
            return True
        return agent_may_write(request, 'winbackcandidate', 'POST')


def _error(exc, code=status.HTTP_400_BAD_REQUEST):
    return Response({'error': str(exc)}, status=code)


def _window(request):
    try:
        days = int(request.data.get('window_days', winback_service.DEFAULT_WINDOW_DAYS))
    except (TypeError, ValueError):
        days = winback_service.DEFAULT_WINDOW_DAYS
    return max(7, min(days, 730))


class WinBackCandidateViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                              mixins.UpdateModelMixin, viewsets.GenericViewSet):
    serializer_class = WinBackCandidateSerializer
    permission_classes = [IsSalesOrAdmin]
    http_method_names = ['get', 'patch', 'post', 'head', 'options']

    def get_queryset(self):
        qs = WinBackCandidate.objects.select_related(
            'company', 'contact', 'churned_contract', 'reviewer',
        )
        params = self.request.query_params
        if params.get('status'):
            qs = qs.filter(status__in=params['status'].split(','))
        if params.get('product') and params['product'] != 'all':
            qs = qs.filter(product=params['product'])
        if params.get('open') == 'true':
            qs = qs.filter(status__in=WinBackCandidate.OPEN_STATUSES)
        return qs.order_by('-churned_on')

    # What the Mac session (an agent token) may do. Everything else that writes needs a person.
    SESSION_ACTIONS = frozenset({'scan', 'queue', 'submit_draft', 'record_outreach', 'session_feedback'})

    def get_permissions(self):
        if self.action in self.SESSION_ACTIONS:
            return [IsSalesOrAdmin(), WinBackSessionAccess()]
        if self.action in ('approve', 'approve_for_gmail'):
            return [IsSalesOrAdmin(), PersonSignedInToWebsite()]
        return [IsSalesOrAdmin(), PersonOnWebsiteForWrites()]

    @action(detail=False, methods=['post'])
    def scan(self, request):
        """Find customers who left in the window. Creates candidates; sends nothing."""
        product = request.data.get('product', 'all')
        if product not in PRODUCTS:
            return _error(f'product must be one of {", ".join(PRODUCTS)}')
        result = winback_service.scan(window_days=_window(request), product=product)
        return Response({
            'created': len(result['created']),
            'already_listed': result['already_listed'],
            'candidates': WinBackCandidateSerializer(result['created'], many=True).data,
        })

    @action(detail=True, methods=['post'])
    def draft(self, request, pk=None):
        """Ask for a draft. Session mode queues it for the Mac session; API mode researches,
        drafts and edits it with the no-ai-slop skill now. Sends nothing."""
        candidate = self.get_object()
        if winback_service.drafter() == 'session':
            try:
                winback_service.request_draft(
                    candidate,
                    offer=request.data.get('offer') or '',
                    instructions=request.data.get('instructions') or '',
                )
            except WinBackError as exc:
                return _error(exc)
            data = WinBackCandidateSerializer(candidate).data
            return Response({**data, 'queued': True}, status=status.HTTP_202_ACCEPTED)
        try:
            winback_service.draft_email(
                candidate,
                offer=request.data.get('offer') or None,
                instructions=request.data.get('instructions') or '',
                refresh_research=str(request.data.get('refresh_research', '')).lower() in ('1', 'true', 'yes'),
            )
        except WinBackError as exc:
            return _error(exc)
        return Response(WinBackCandidateSerializer(candidate).data)

    @action(detail=True, methods=['post'])
    def research(self, request, pk=None):
        """Research the customer again (web search plus CRM history). Sends nothing."""
        candidate = self.get_object()
        try:
            winback_service.research_customer(candidate)
        except WinBackError as exc:
            return _error(exc)
        return Response(WinBackCandidateSerializer(candidate).data)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """Send the draft, as edited by the reviewer. A person must be signed in."""
        candidate = self.get_object()
        try:
            candidate = winback_service.approve_and_send(
                candidate, request.user,
                subject=request.data.get('subject'),
                body_html=request.data.get('body_html'),
            )
        except WinBackError as exc:
            return _error(exc)
        return Response(WinBackCandidateSerializer(candidate).data)

    @action(detail=True, methods=['post'], url_path='approve-for-gmail')
    def approve_for_gmail(self, request, pk=None):
        """Approve the draft, as edited by the reviewer, for the Mac session to put in
        Norbert's Gmail drafts. Nothing is sent. A person must be signed in."""
        candidate = self.get_object()
        try:
            candidate = winback_service.approve_for_gmail(
                candidate, request.user,
                subject=request.data.get('subject'),
                body_html=request.data.get('body_html'),
            )
        except WinBackError as exc:
            return _error(exc)
        return Response(WinBackCandidateSerializer(candidate).data)

    # ------------------------------------------------------------ Mac session

    @action(detail=False, methods=['get'])
    def queue(self, request):
        """Everything the Mac session needs: rules, playbook, no-ai-slop skill, customers to
        draft, approved emails to put in Gmail drafts, and sent emails to watch for replies."""
        try:
            limit = int(request.query_params.get('limit', 10))
        except (TypeError, ValueError):
            limit = 10
        return Response(winback_service.session_queue(limit=limit))

    @action(detail=True, methods=['post'], url_path='submit-draft')
    def submit_draft(self, request, pk=None):
        """The Mac session hands in research and a draft. It waits for a person to review."""
        candidate = self.get_object()
        try:
            winback_service.submit_draft(candidate, request.data)
        except WinBackError as exc:
            return _error(exc)
        return Response(WinBackCandidateSerializer(candidate).data)

    @action(detail=True, methods=['post'], url_path='record-outreach')
    def record_outreach(self, request, pk=None):
        """The Mac session reports state 'gmail_draft' (draft made) or 'sent' (Norbert sent it
        from Gmail; include message_id and sent_at)."""
        candidate = self.get_object()
        sent_at = request.data.get('sent_at')
        when = None
        if sent_at:
            when = parse_datetime(str(sent_at))
            if when is None:
                return _error('sent_at must be an ISO date-time.')
            if timezone.is_naive(when):
                when = timezone.make_aware(when)
            when = min(when, timezone.now())
        try:
            winback_service.record_outreach(
                candidate, request.data.get('state', ''),
                message_id=str(request.data.get('message_id') or ''), sent_at=when,
            )
        except WinBackError as exc:
            return _error(exc)
        return Response(WinBackCandidateSerializer(candidate).data)

    @action(detail=True, methods=['post'], url_path='session-feedback')
    def session_feedback(self, request, pk=None):
        """A reply the Mac session found in Gmail: text, message_id, and its own reading
        (churn_reason, churn_reason_detail, sentiment, win_back_likelihood, suggested_next_step)."""
        candidate = self.get_object()
        try:
            winback_service.record_session_feedback(candidate, request.data)
        except WinBackError as exc:
            return _error(exc)
        return Response(WinBackCandidateSerializer(candidate).data)

    @action(detail=True, methods=['post'])
    def skip(self, request, pk=None):
        candidate = self.get_object()
        try:
            winback_service.reject(candidate, request.user, note=request.data.get('note', ''))
        except WinBackError as exc:
            return _error(exc)
        return Response(WinBackCandidateSerializer(candidate).data)

    @action(detail=True, methods=['post'])
    def feedback(self, request, pk=None):
        """Record what the customer said (call notes, a forwarded reply); Claude classifies it."""
        candidate = self.get_object()
        source = request.data.get('source', 'manual')
        if source not in ('manual', 'call', 'email_reply'):
            source = 'manual'
        try:
            winback_service.record_feedback(candidate, request.data.get('text', ''), source=source)
        except WinBackError as exc:
            return _error(exc)
        return Response(WinBackCandidateSerializer(candidate).data)

    @action(detail=True, methods=['post'])
    def outcome(self, request, pk=None):
        candidate = self.get_object()
        try:
            winback_service.set_outcome(candidate, request.data.get('outcome', ''), request.data.get('note', ''))
        except WinBackError as exc:
            return _error(exc)
        return Response(WinBackCandidateSerializer(candidate).data)

    @action(detail=False, methods=['get'])
    def summary(self, request):
        from collections import Counter
        qs = WinBackCandidate.objects.all()
        return Response({
            'by_status': dict(Counter(qs.values_list('status', flat=True))),
            'by_reason': dict(Counter(qs.exclude(churn_reason='unknown').values_list('churn_reason', flat=True))),
            'pending_review': qs.filter(status='pending_review').count(),
            'approved': qs.filter(status='approved').count(),
            'queued_for_session': qs.filter(
                status__in=('identified', 'pending_review'), draft_requested_at__isnull=False,
            ).count(),
            'default_offer': winback_service.default_offer(),
            'drafter': winback_service.drafter(),
        })


def _product(value):
    product = value or ''
    if product == 'all':
        product = ''
    if product and product not in PRODUCTS:
        raise WinBackError(f'product must be one of {", ".join(PRODUCTS)}')
    return product


class ChurnInsightReportViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ChurnInsightReportSerializer
    permission_classes = [IsSalesOrAdmin]
    queryset = ChurnInsightReport.objects.all()

    def get_permissions(self):
        if self.action in ('inputs', 'submit'):
            return [IsSalesOrAdmin(), WinBackSessionAccess()]
        return [IsSalesOrAdmin(), PersonOnWebsiteForWrites()]

    @action(detail=False, methods=['get'])
    def inputs(self, request):
        """What an insights report is written from (Mac session). Reads only."""
        try:
            days = int(request.query_params.get('window_days', winback_service.DEFAULT_WINDOW_DAYS))
        except (TypeError, ValueError):
            days = winback_service.DEFAULT_WINDOW_DAYS
        try:
            data = winback_service.insight_inputs(max(7, min(days, 730)), _product(request.query_params.get('product')))
        except WinBackError as exc:
            return _error(exc)
        return Response({**data, 'instructions': winback_service.INSIGHTS_TASK})

    @action(detail=False, methods=['post'])
    def submit(self, request):
        """The Mac session hands in its analysis: summary and plan_markdown (5 steps)."""
        try:
            inputs = winback_service.insight_inputs(_window(request), _product(request.data.get('product')))
            report = winback_service.save_insights(
                inputs, request.data.get('summary'), request.data.get('plan_markdown'),
                str(request.data.get('model') or winback_service.SESSION_MODEL_LABEL), user=None,
            )
        except WinBackError as exc:
            return _error(exc)
        return Response(ChurnInsightReportSerializer(report).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'])
    def generate(self, request):
        """API mode: Claude analyses why customers left and writes a 5-step improvement plan."""
        try:
            product = _product(request.data.get('product'))
        except WinBackError as exc:
            return _error(exc)
        try:
            report = winback_service.generate_insights(
                window_days=_window(request), product=product, user=request.user,
            )
        except WinBackError as exc:
            return _error(exc)
        return Response(ChurnInsightReportSerializer(report).data, status=status.HTTP_201_CREATED)
