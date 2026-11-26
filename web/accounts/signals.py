from django.contrib.auth.models import Group, Permission
from django.db.models.signals import post_migrate, post_save
from django.dispatch import receiver
from .models import User


@receiver(post_migrate)
def setup_roles(sender, **kwargs):
    if sender.name != "releases":
        return
    users, _ = Group.objects.get_or_create(name="User")
    testers, _ = Group.objects.get_or_create(name="Tester")
    developers, _ = Group.objects.get_or_create(name="Developer")
    admins, _ = Group.objects.get_or_create(name="Admin")
    # Arbitrary auth permissions and superuser promotion stay under superuser control.
    from django.db.models import Q
    social = Permission.objects.filter(
        Q(content_type__app_label="community", codename__in=["add_post", "add_comment", "add_reaction", "add_contentreport"])
        | Q(content_type__app_label="feedback", codename__in=["add_bugreport", "add_featurerequest", "add_featurevote", "add_featurecomment"])
        | Q(content_type__app_label="releases", codename="add_betaapplication"))
    users.permissions.set(social)
    tester_permissions = Permission.objects.filter(
        Q(pk__in=social.values("pk")) | Q(content_type__app_label="reports", codename__in=["add_testreport", "view_testreport", "view_testsession"]))
    testers.permissions.set(tester_permissions)
    developer_permissions = Permission.objects.filter(
        Q(pk__in=tester_permissions.values("pk"))
        | Q(content_type__app_label="reports", codename__in=["view_analytics", "view_all_reports"])
        | Q(content_type__app_label="feedback", codename__in=["manage_bugreport", "manage_featurerequest", "add_bugcomment"])
        | Q(content_type__app_label="community", codename="publish_announcement")
        | Q(content_type__app_label="experiments"))
    developers.permissions.set(developer_permissions)
    admins.permissions.set(Permission.objects.filter(
        Q(pk__in=developer_permissions.values("pk"))
        | Q(content_type__app_label__in=["community", "feedback", "releases"])
        | Q(content_type__app_label="reports", codename__in=["view_testreport", "view_testsession", "view_analytics", "view_all_reports"])
        | Q(content_type__app_label="accounts", codename__in=["view_userprofile", "change_userprofile"])
        | Q(content_type__app_label__in=["analyses", "experiments"])
        | Q(content_type__app_label="accounts", codename__in=["view_user", "add_user", "change_user"])
        | Q(content_type__app_label="core", codename="view_auditlog")))


@receiver(post_save, sender=User)
def assign_user_group(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        group, _ = Group.objects.get_or_create(name="User")
        instance.groups.add(group)
