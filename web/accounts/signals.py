from django.contrib.auth.models import Group, Permission
from django.db.models.signals import post_migrate, post_save
from django.dispatch import receiver
from .models import User


@receiver(post_migrate)
def setup_roles(sender, **kwargs):
    if sender.name != "experiments":
        return
    Group.objects.get_or_create(name="User")
    admins, _ = Group.objects.get_or_create(name="Admin")
    # Arbitrary auth permissions and superuser promotion stay under superuser control.
    from django.db.models import Q
    admins.permissions.set(Permission.objects.filter(
        Q(content_type__app_label__in=["analyses", "experiments"])
        | Q(content_type__app_label="accounts", codename__in=["view_user", "add_user", "change_user"])
        | Q(content_type__app_label="core", codename="view_auditlog")))


@receiver(post_save, sender=User)
def assign_user_group(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        group, _ = Group.objects.get_or_create(name="User")
        instance.groups.add(group)
