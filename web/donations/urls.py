from django.urls import path

from . import demo, views

app_name = "donations"
urlpatterns = [
    path("freedompay/start/", views.freedompay_start, name="freedompay_start"),
    # No trailing slash: FreedomPay signs with the last path segment ("result").
    path("freedompay/result", views.freedompay_result, name="freedompay_result"),
    path("<uuid:pk>/return/<str:outcome>/", views.freedompay_return, name="freedompay_return"),
    path("<uuid:pk>/", views.donation_status, name="status"),
    # Simulated payment, only with DONATION_DEMO_MODE: no money, no card data, no provider;
    # the outcome is stored as a Donation with provider "demo" and is_test=True.
    path("demo/start/", demo.start, name="demo_start"),
    path("demo/pay/<str:token>/", demo.pay, name="demo_pay"),
    path("demo/<uuid:pk>/", demo.result, name="demo_result"),
]
