from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path

from accounts import views as account_views
from warehouse import views as wh


def root(request):
    return JsonResponse({"service": "warehouse-management-api", "health": "/api/health/", "docs": "See README.md"})


api = [
    path("health/", wh.health),
    path("auth/login/", account_views.login),
    path("auth/logout/", account_views.logout),
    path("auth/me/", account_views.me),
    path("users/", account_views.user_list),
    path("users/<int:pk>/", account_views.user_detail),
    path("users/<int:pk>/set-password/", account_views.user_set_password),
    path("warehouse/", wh.warehouse_state),
    path("locations/<str:code>/", wh.location_detail),
    path("locations/<str:code>/unload/", wh.unload_location),
    path("pallets/", wh.pallet_list),
    path("pallets/load/", wh.load_pallet),
    path("pallets/<int:pk>/", wh.pallet_detail),
    path("movements/", wh.movement_list),
    path("dashboard/", wh.dashboard),
    path("auditor/dashboard/", wh.auditor_dashboard),
    path("shuttles/", wh.shuttle_list),
    path("shuttles/<int:pk>/", wh.shuttle_detail),
]

urlpatterns = [
    path("", root),
    path("django-admin/", admin.site.urls),
    path("api/", include(api)),
]
