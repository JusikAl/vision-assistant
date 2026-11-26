from django.urls import path
from . import views

app_name = "reports"
urlpatterns = [
    path("", views.index, name="index"), path("import/", views.upload, name="import"),
    path("<uuid:pk>/", views.detail, name="detail"), path("<uuid:pk>/download/", views.download, name="download"),
    path("<uuid:pk>/delete/", views.delete, name="delete"),
]
