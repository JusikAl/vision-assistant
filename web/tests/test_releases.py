from datetime import timedelta
from django.contrib import admin
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone
from core.models import AuditLog
from releases.models import AppRelease, BetaApplication
from reports.importer import import_report
from .helpers import PlatformTestCase
from .tz17_helpers import json_file, role


class ReleaseTests(PlatformTestCase):
    def release(self, code=1, **kwargs):
        data = dict(version_name=f"test-{code}", version_code=code, release_date=timezone.localdate(), channel="beta",
                    description="Тестовый релиз", apk_url="https://example.test/navisense.apk", apk_sha256="a" * 64, min_android="10")
        data.update(kwargs)
        return AppRelease.objects.create(**data)

    def test_only_published_nonfuture_releases_are_public(self):
        private = self.release()
        future = self.release(2, is_published=True, release_date=timezone.localdate() + timedelta(days=1))
        active = self.release(3, is_published=True, is_active=True)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("releases:detail", args=[private.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("releases:detail", args=[future.pk])).status_code, 404)
        self.assertContains(self.client.get(reverse("releases:index")), active.version_name)
        self.assertRedirects(self.client.get(reverse("download")), reverse("releases:detail", args=[active.pk]))
        self.assertContains(self.client.get(reverse("beta")), active.version_name)

    def test_no_release_means_no_fabricated_download(self):
        self.client.logout()
        response = self.client.get(reverse("download"))
        self.assertContains(response, "ещё не опубликована")
        self.assertNotContains(response, "navisense.apk")

    def test_release_validates_https_url_and_checksum(self):
        release = self.release()
        release.apk_url = "javascript:alert(1)"
        with self.assertRaises(ValidationError):
            release.full_clean()
        release.apk_url = "https://example.test/app.apk"
        release.apk_sha256 = "not-a-checksum"
        with self.assertRaises(ValidationError):
            release.full_clean()

    def test_database_prevents_multiple_active_or_unpublished_active_releases(self):
        self.release(is_published=True, is_active=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.release(2, is_published=True, is_active=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.release(3, is_active=True)

    def test_beta_application_requires_consent_and_does_not_self_grant_tester(self):
        response = self.client.post(reverse("beta_apply"), {"motivation": "Помочь тестировать"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(BetaApplication.objects.exists())
        response = self.client.post(reverse("beta_apply"), {"motivation": "Помочь тестировать", "device_model": "Test Phone", "consent": "on", "status": "accepted"})
        self.assertRedirects(response, reverse("beta"))
        self.assertEqual(BetaApplication.objects.get().status, "pending")
        self.assertFalse(self.user.groups.filter(name="Tester").exists())
        self.client.post(reverse("beta_apply"), {"motivation": "Повтор", "consent": "on"})
        self.assertEqual(BetaApplication.objects.count(), 1)

    def test_admin_acceptance_grants_tester_and_audits_action(self):
        application = BetaApplication.objects.create(user=self.user, motivation="Тест", consent=True)
        request = RequestFactory().post("/admin/")
        request.user = self.admin
        model_admin = admin.site._registry[BetaApplication]
        model_admin.accept(request, BetaApplication.objects.filter(pk=application.pk))
        application.refresh_from_db()
        self.assertEqual(application.status, "accepted")
        self.assertTrue(self.user.groups.filter(name="Tester").exists())
        self.assertTrue(AuditLog.objects.filter(action="beta.accept").exists())

    def test_admin_activate_withdraw_and_old_current_release(self):
        old = self.release(is_published=True, is_active=True)
        new = self.release(2)
        request = RequestFactory().post("/admin/")
        request.user = self.admin
        model_admin = admin.site._registry[AppRelease]
        model_admin.activate(request, AppRelease.objects.filter(pk=new.pk))
        old.refresh_from_db()
        new.refresh_from_db()
        self.assertFalse(old.is_active)
        self.assertTrue(new.is_active)
        self.assertTrue(new.is_published)
        model_admin.withdraw(request, AppRelease.objects.filter(pk=new.pk))
        new.refresh_from_db()
        self.assertFalse(new.is_published)
        self.assertFalse(new.is_active)

    def test_admin_model_pages_and_private_report_readonly(self):
        report = import_report(json_file(), self.user)
        release = self.release()
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        names = ["admin:community_post_changelist", "admin:community_comment_changelist", "admin:community_contentreport_changelist",
                 "admin:feedback_bugreport_changelist", "admin:feedback_featurerequest_changelist", "admin:releases_apprelease_changelist",
                 "admin:releases_betaapplication_changelist", "admin:reports_testsession_changelist", "admin:reports_testreport_changelist"]
        for name in names:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        response = self.client.get(reverse("admin:reports_testreport_change", args=[report.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="payload"')
        self.assertEqual(self.client.get(reverse("admin:reports_testreport_delete", args=[report.pk])).status_code, 403)

    def test_developer_is_not_implicitly_staff_and_cannot_access_admin(self):
        role(self.user, "Developer")
        self.assertFalse(self.user.is_staff)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
        self.assertEqual(self.client.get(reverse("analytics")).status_code, 200)

    def test_managed_roles_do_not_include_arbitrary_auth_permissions(self):
        for name in ["User", "Tester", "Developer", "Admin"]:
            self.assertFalse(Group.objects.get(name=name).permissions.filter(content_type__app_label="auth").exists())
