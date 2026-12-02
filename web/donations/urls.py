from django.urls import path

from . import views

app_name = "donations"
urlpatterns = [
    path("freedompay/start/", views.freedompay_start, name="freedompay_start"),
    # No trailing slash: FreedomPay signs with the last path segment ("result").
    path("freedompay/result", views.freedompay_result, name="freedompay_result"),
    path("<uuid:pk>/return/<str:outcome>/", views.freedompay_return, name="freedompay_return"),
    path("<uuid:pk>/", views.donation_status, name="status"),
]
