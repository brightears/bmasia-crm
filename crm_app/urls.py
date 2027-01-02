from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import (
    TokenRefreshView,
    TokenVerifyView,
)
from . import views, admin_views
from .login_throttle import ThrottledTokenObtainPairView, throttled_obtain_auth_token
from .rene_views import ReneTokenCapabilitiesView
from .cara_api import CaraCapabilitiesView, CaraCustomerCareView
from .cara_care_writes import CaraCareSummaryView, CaraTouchCreateView
from .cara_cases import CaraCasesView
from .music_assistant_api import COLLECTIONS, MusicAssistantCapabilitiesView, MusicAssistantCollectionView
from .timeline_views import CompanyTimelineView
from .renewals_views import RenewalsView, RenewalTrackingView
from .sales_overview_views import SalesDealsView, SalesOverviewView
from .winback_views import ChurnInsightReportViewSet, WinBackCandidateViewSet
from .data_quality_views import DataQualityCheckView, DataQualitySummaryView

# Create a router and register our viewsets
router = DefaultRouter()
router.register(r'users', views.UserViewSet, basename='user')
router.register(r'companies', views.CompanyViewSet, basename='company')
router.register(r'contacts', views.ContactViewSet, basename='contact')
router.register(r'notes', views.NoteViewSet, basename='note')
router.register(r'tasks', views.TaskViewSet, basename='task')
router.register(r'opportunities', views.OpportunityViewSet, basename='opportunity')
router.register(r'opportunity-activities', views.OpportunityActivityViewSet, basename='opportunityactivity')
router.register(r'contracts', views.ContractViewSet, basename='contract')
router.register(r'invoices', views.InvoiceViewSet, basename='invoice')
router.register(r'quotes', views.QuoteViewSet, basename='quote')
router.register(r'audit-logs', views.AuditLogViewSet, basename='auditlog')
router.register(r'dashboard', views.DashboardViewSet, basename='dashboard')
router.register(r'campaigns', views.CampaignViewSet, basename='campaign')
router.register(r'automation', views.AutomationViewSet, basename='automation')
router.register(r'email-templates', views.EmailTemplateViewSet, basename='emailtemplate')
router.register(r'email-sequences', views.EmailSequenceViewSet, basename='emailsequence')
router.register(r'sequence-steps', views.SequenceStepViewSet, basename='sequencestep')
router.register(r'sequence-enrollments', views.SequenceEnrollmentViewSet, basename='sequenceenrollment')
router.register(r'sequence-executions', views.SequenceStepExecutionViewSet, basename='sequencestepexecution')
router.register(r'segments', views.CustomerSegmentViewSet, basename='segment')
router.register(r'tickets', views.TicketViewSet, basename='ticket')
router.register(r'ticket-comments', views.TicketCommentViewSet, basename='ticketcomment')
router.register(r'ticket-attachments', views.TicketAttachmentViewSet, basename='ticketattachment')

# Knowledge Base routes
router.register(r'kb/categories', views.KBCategoryViewSet, basename='kb-category')
router.register(r'kb/tags', views.KBTagViewSet, basename='kb-tag')
router.register(r'kb/articles', views.KBArticleViewSet, basename='kb-article')
router.register(r'kb/article-views', views.KBArticleViewViewSet, basename='kb-article-view')
router.register(r'kb/article-ratings', views.KBArticleRatingViewSet, basename='kb-article-rating')
router.register(r'kb/article-relations', views.KBArticleRelationViewSet, basename='kb-article-relation')
router.register(r'kb/article-attachments', views.KBArticleAttachmentViewSet, basename='kb-article-attachment')
router.register(r'kb/ticket-articles', views.TicketKBArticleViewSet, basename='kb-ticket-article')

# Equipment Management routes - Equipment types removed, replaced by Device model
router.register(r'devices', views.DeviceViewSet, basename='device')
router.register(r'zones', views.ZoneViewSet, basename='zone')
router.register(r'client-tech-details', views.ClientTechDetailViewSet, basename='client-tech-detail')

# Static Documents routes
router.register(r'static-documents', views.StaticDocumentViewSet, basename='static-document')

# Contract Content Management routes
router.register(r'contract-templates', views.ContractTemplateViewSet, basename='contract-template')
router.register(r'service-package-items', views.ServicePackageItemViewSet, basename='service-package-item')
router.register(r'corporate-pdf-templates', views.CorporatePdfTemplateViewSet, basename='corporate-pdf-template')
router.register(r'contract-documents', views.ContractDocumentViewSet, basename='contract-document')

# Settings routes
router.register(r'seasonal-trigger-dates', views.SeasonalTriggerDateViewSet, basename='seasonal-trigger-date')

# Revenue Dashboard routes
router.register(r'revenue', views.RevenueViewSet, basename='revenue')

# AR Aging routes
router.register(r'ar-aging', views.ARAgingViewSet, basename='ar-aging')

# Expense Module routes (Phase 3 - Finance Module)
router.register(r'vendors', views.VendorViewSet, basename='vendor')
router.register(r'expense-categories', views.ExpenseCategoryViewSet, basename='expense-category')
router.register(r'recurring-expenses', views.RecurringExpenseViewSet, basename='recurring-expense')
router.register(r'expenses', views.ExpenseEntryViewSet, basename='expense')
router.register(r'ap-aging', views.APAgingViewSet, basename='ap-aging')

# P&L Report routes (Phase 4 - Finance Module)
router.register(r'profit-loss', views.ProfitLossViewSet, basename='profit-loss')

# Cash Flow routes (Phase 5 - Finance Module)
router.register(r'cash-flow', views.CashFlowViewSet, basename='cash-flow')

# Balance Sheet routes (Phase 6 - Finance Module)
router.register(r'balance-sheet', views.BalanceSheetViewSet, basename='balance-sheet')

# Revenue Recognition / Revenue Accrual
router.register(r'revenue-recognition', views.RevenueRecognitionViewSet, basename='revenue-recognition')

# Action Center (Today page)
router.register(r'action-center', views.ActionCenterViewSet, basename='action-center')

# Email delivery tracking (read-only)
router.register(r'email-logs', views.EmailLogViewSet, basename='email-log')

# Sales Automation routes
router.register(r'prospect-sequences', views.ProspectSequenceViewSet, basename='prospect-sequence')
router.register(r'prospect-enrollments', views.ProspectEnrollmentViewSet, basename='prospect-enrollment')
router.register(r'prospect-replies', views.ProspectReplyViewSet, basename='prospect-reply')
router.register(r'ai-email-drafts', views.AIEmailDraftViewSet, basename='ai-email-draft')
router.register(r'winback-candidates', WinBackCandidateViewSet, basename='winback-candidate')
router.register(r'churn-insights', ChurnInsightReportViewSet, basename='churn-insight')
router.register(r'research-leads', views.ResearchLeadViewSet, basename='research-lead')
router.register(r'lead-research-runs', views.LeadResearchRunViewSet, basename='lead-research-run')

# The API URLs are now determined automatically by the router.
urlpatterns = [
    path('v1/cara/capabilities/', CaraCapabilitiesView.as_view(), name='cara-capabilities'),
    path('v1/cara/customer-care/', CaraCustomerCareView.as_view(), name='cara-customer-care'),
    # Cara care writes: Cara bearer only, and only while CARA_CARE_WRITES_ENABLED is on.
    path('v1/cara/touches/', CaraTouchCreateView.as_view(), name='cara-touches'),
    path(
        'v1/cara/companies/<uuid:company_id>/care-summary/',
        CaraCareSummaryView.as_view(),
        name='cara-care-summary',
    ),
    # Client requests as cases: Cara bearer only, and only while CARA_CASES_ENABLED is on as well.
    path('v1/cara/cases/', CaraCasesView.as_view(), name='cara-cases'),
    # Leia and Aria, the music designers' assistants: GET only, each with its own key.
    path('v1/music-assistant/', MusicAssistantCapabilitiesView.as_view(), name='music-assistant'),
    *[
        path(
            f'v1/music-assistant/{name}/',
            MusicAssistantCollectionView.as_view(),
            {'collection': name},
            name=f'music-assistant-{name}',
        )
        for name in COLLECTIONS
    ],
    # These exact paths precede the router. Rene's opaque credential is
    # accepted nowhere else and this surface allows GET only.
    path(
        'v1/auth/token-capabilities/',
        ReneTokenCapabilitiesView.as_view(),
        name='rene-token-capabilities',
    ),
    # Read-only company timeline (crm_app/timeline.py).
    path(
        'v1/companies/<uuid:company_id>/timeline/',
        CompanyTimelineView.as_view(),
        name='company-timeline',
    ),
    # Renewals page (read-only); see renewals_views.py.
    path('v1/renewals/', RenewalsView.as_view(), name='renewals'),
    # Follow-up dates and remark of one term, by people only.
    path('v1/renewals/<uuid:contract_id>/tracking/', RenewalTrackingView.as_view(), name='renewal-tracking'),
    # Read-only data-quality checks (Today's "Needs fixing" card and page).
    path('v1/data-quality/', DataQualitySummaryView.as_view(), name='data-quality'),
    path('v1/data-quality/<slug:key>/', DataQualityCheckView.as_view(), name='data-quality-check'),
    # The Sales page and the deal lists behind its figures (read-only); see sales_overview_views.py.
    path('v1/sales-overview/', SalesOverviewView.as_view(), name='sales-overview'),
    path('v1/sales-overview/deals/', SalesDealsView.as_view(), name='sales-overview-deals'),
    path('v1/', include(router.urls)),

    # Authentication endpoints
    path('v1/auth/login/', views.AuthViewSet.as_view({'post': 'login'}), name='auth_login'),
    path('v1/auth/refresh/', views.AuthViewSet.as_view({'post': 'refresh'}), name='auth_refresh'),
    path('v1/auth/logout/', views.AuthViewSet.as_view({'post': 'logout'}), name='auth_logout'),
    path('v1/auth/me/', views.AuthViewSet.as_view({'get': 'me'}), name='auth_me'),

    # JWT token endpoints (fallback)
    path('v1/jwt/token/', ThrottledTokenObtainPairView.as_view(), name='jwt_token_obtain_pair'),
    path('v1/jwt/token/refresh/', TokenRefreshView.as_view(), name='jwt_token_refresh'),
    path('v1/jwt/token/verify/', TokenVerifyView.as_view(), name='jwt_token_verify'),

    # Legacy token auth
    path('auth/token/', throttled_obtain_auth_token, name='api_token_auth'),

    # Admin custom views
    path('admin/send-email/', admin_views.send_email_view, name='admin_send_email'),
    path('admin/send-email/<uuid:template_id>/', admin_views.send_email_view, name='admin_send_email_template'),
    path('admin/send-email/company/<uuid:company_id>/', admin_views.send_email_view, name='admin_send_email_company'),
    path('admin/bulk-email/<uuid:template_id>/', admin_views.preview_bulk_email_view, name='admin_bulk_email'),

    # Email preview views
    path('admin/preview-email/', admin_views.preview_email_view, name='admin_preview_email'),
    path('admin/preview-email/<uuid:template_id>/', admin_views.preview_email_view, name='admin_preview_email_template'),
    path('admin/preview-email/company/<uuid:company_id>/', admin_views.preview_email_view, name='admin_preview_email_company'),
    path('admin/preview-template/<uuid:template_id>/', admin_views.preview_template_view, name='admin_preview_template'),
    path('admin/send-test-email/', admin_views.send_test_email_view, name='admin_send_test_email'),
]
