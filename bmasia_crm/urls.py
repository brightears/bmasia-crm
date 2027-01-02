"""
URL configuration for bmasia_crm project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView
from crm_app.login_throttle import throttled_obtain_auth_token
from crm_app.rene_mcp_server import RenePhase2MCPView
from crm_app.views import email_tracking_pixel
from crm_app.health import healthz

urlpatterns = [
    path('healthz/', healthz, name='healthz'),  # process is up; unauthenticated, no database
    path('healthz', healthz),  # the same without the slash (no redirect for health checkers)
    path('admin/', admin.site.urls),
    path('api/v1/', include('agent_inbox.urls')),  # activities and change proposals
    path('api/v1/', include('case_routing.urls')),  # who gets a case
    path('api/v1/', include('beat_breeze_link.urls')),  # what Beat Breeze reports, and its links to clients
    path('api/', include('crm_app.urls')),  # API endpoints under /api/
    path('api-auth/', include('rest_framework.urls')),
    path(
        'mcp/rene-phase2/',
        RenePhase2MCPView.as_view(),
        name='rene_phase2_mcp',
    ),
    path('', include('mcp_server.urls')),  # MCP server at /mcp/
    path('api-token-auth/', throttled_obtain_auth_token, name='api_token_auth'),  # DRF token auth (rate limited)
    # SECURITY 2026-07-02: removed unauthenticated setup-admin/reset-admin routes. To create or reset
    # the admin user, run the `createadmin` / `reset_admin` management commands from a shell; they take
    # the password from ADMIN_INITIAL_PASSWORD or an interactive prompt and have no default.
    # Email open tracking pixel (unauthenticated - called by email clients)
    path('t/<str:token>/', email_tracking_pixel, name='email_tracking_pixel'),
    # For now, redirect root to admin until React frontend is properly deployed
    path('', RedirectView.as_view(url='/admin/', permanent=False)),
]
