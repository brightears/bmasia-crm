from django.urls import include, path

from bmasia_crm.urls import urlpatterns as project_urls

urlpatterns = [path('api/v1/', include('case_routing.urls')), *project_urls]
