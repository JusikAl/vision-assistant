from django.urls import path
from . import views

app_name = "community"
urlpatterns = [
    path("", views.index, name="index"), path("create/", views.edit, name="create"),
    path("posts/<int:pk>/", views.detail, name="detail"), path("posts/<int:pk>/edit/", views.edit, name="edit"),
    path("posts/<int:pk>/delete/", views.delete, name="delete"), path("posts/<int:pk>/comments/", views.comment, name="comment"),
    path("comments/<int:pk>/delete/", views.delete_comment, name="delete_comment"),
    path("posts/<int:pk>/react/", views.react, name="react"), path("posts/<int:pk>/report/", views.report, name="report"),
    path("posts/<int:pk>/moderate/", views.moderate, name="moderate"), path("members/<str:username>/", views.member, name="member"),
]
