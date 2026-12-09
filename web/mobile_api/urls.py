from django.urls import path

from . import views

app_name = "mobile_api"
urlpatterns = [
    path("api/mobile/v1/status/", views.status, name="status"),
    path("api/mobile/v1/describe/", views.describe, name="describe"),
    path("api/mobile/v1/places/", views.places, name="places"),
    path("api/mobile/v1/route/", views.route, name="route"),
    path("api/mobile/v1/zones/", views.zones, name="zones"),
    path("profile/devices/new/", views.token_create, name="token_create"),
    path("profile/devices/<uuid:pk>/revoke/", views.token_revoke, name="token_revoke"),
]
