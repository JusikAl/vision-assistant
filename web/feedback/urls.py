from django.urls import path
from . import views

app_name = "feedback"
urlpatterns = [
    path("bugs/", views.index, name="bugs"), path("bugs/create/", views.create, name="bug_create"),
    path("bugs/<int:pk>/", views.detail, name="bug_detail"), path("bugs/<int:pk>/comments/", views.comment, name="bug_comment"),
    path("bugs/<int:pk>/manage/", views.manage, name="bug_manage"),
    path("features/", views.index, {"kind": "features"}, name="features"),
    path("features/create/", views.create, {"kind": "features"}, name="feature_create"),
    path("features/<int:pk>/", views.detail, {"kind": "features"}, name="feature_detail"),
    path("features/<int:pk>/comments/", views.comment, {"kind": "features"}, name="feature_comment"),
    path("features/<int:pk>/manage/", views.manage, {"kind": "features"}, name="feature_manage"),
    path("features/<int:pk>/vote/", views.vote, name="vote"),
]
