"""Routes under /api/v1/ (included from bmasia_crm/urls.py)."""
from django.urls import path

from beat_breeze_link import api

urlpatterns = [
    path('beat-breeze/sync/', api.SyncView.as_view(), name='beat-breeze-sync'),
    path('beat-breeze/status/', api.StatusView.as_view(), name='beat-breeze-status'),
    path('beat-breeze/accounts/', api.AccountsView.as_view(), name='beat-breeze-accounts'),
    path('beat-breeze/accounts/<uuid:pk>/link/', api.LinkView.as_view(), name='beat-breeze-link'),
    path('beat-breeze/accounts/<uuid:pk>/create-client/', api.CreateClientView.as_view(),
         name='beat-breeze-create-client'),
    path('beat-breeze/changes/', api.ChangesView.as_view(), name='beat-breeze-changes'),
    path('beat-breeze/only-in-crm/', api.OnlyInCrmView.as_view(), name='beat-breeze-only-in-crm'),
]
