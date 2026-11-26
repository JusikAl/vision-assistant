from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse
from community.models import Post
from core.models import AuditLog
from feedback.models import BugComment, BugReport, BugStatusHistory, FeatureComment, FeatureRequest, FeatureVote
from reports.importer import import_report
from .helpers import PlatformTestCase
from .tz17_helpers import json_file, role, schema2


class FeedbackTests(PlatformTestCase):
    def bug(self, author=None, **kwargs):
        return BugReport.objects.create(author=author or self.user, title="Ошибка озвучивания", description="Описание", **kwargs)

    def feature(self):
        return FeatureRequest.objects.create(author=self.user, title="Новая команда", description="Описание функции")

    def test_private_bug_creation_does_not_create_social_post_and_status_cannot_be_forged(self):
        response = self.client.post(reverse("feedback:bug_create"), {"title": "Ошибка", "description": "Описание", "category": "tts", "priority": "high", "is_private": "on", "status": "resolved", "assigned_to": self.other.pk})
        bug = BugReport.objects.get()
        self.assertRedirects(response, reverse("feedback:bug_detail", args=[bug.pk]))
        self.assertTrue(bug.is_private)
        self.assertEqual(bug.status, "open")
        self.assertIsNone(bug.assigned_to)
        self.assertFalse(Post.objects.exists())
        self.assertEqual(bug.history.count(), 1)

    def test_private_bug_visible_only_to_author_and_authorized_developer(self):
        bug = self.bug(self.other)
        self.assertEqual(self.client.get(reverse("feedback:bug_detail", args=[bug.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("feedback:bugs")), bug.title)
        role(self.user, "Developer")
        self.assertContains(self.client.get(reverse("feedback:bug_detail", args=[bug.pk])), bug.title)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("feedback:bug_detail", args=[bug.pk])).status_code, 404)

    def test_public_bug_never_exposes_private_session_links(self):
        report = import_report(json_file(), self.user)
        bug = self.bug(is_private=False, session=report.session)
        self.client.logout()
        response = self.client.get(reverse("feedback:bug_detail", args=[bug.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, str(report.session_id))
        self.assertNotContains(response, self.user.email)

    def test_user_can_attach_only_own_report(self):
        foreign = import_report(json_file(), self.other)
        data = {"title": "Ошибка", "description": "Описание", "category": "other", "priority": "low", "is_private": "on", "session": foreign.session_id}
        self.assertEqual(self.client.post(reverse("feedback:bug_create"), data).status_code, 200)
        self.assertFalse(BugReport.objects.exists())
        own = import_report(json_file(schema2()), self.user)
        data["session"] = own.session_id
        self.assertEqual(self.client.post(reverse("feedback:bug_create"), data).status_code, 302)
        self.assertEqual(BugReport.objects.get().session_id, own.session_id)

    def test_bug_status_history_assignments_and_permission_checks(self):
        bug = self.bug()
        url = reverse("feedback:bug_manage", args=[bug.pk])
        self.assertEqual(self.client.post(url, {"status": "progress", "priority": "high"}).status_code, 403)
        role(self.user, "Developer")
        response = self.client.post(url, {"status": "progress", "priority": "critical", "assigned_to": self.user.pk})
        self.assertEqual(response.status_code, 302)
        bug.refresh_from_db()
        self.assertEqual(bug.assigned_to, self.user)
        self.assertEqual(bug.status, "progress")
        row = BugStatusHistory.objects.get()
        self.assertEqual((row.old_status, row.new_status), ("open", "progress"))
        self.assertTrue(AuditLog.objects.filter(action="feedback.manage").exists())
        self.client.post(url, {"status": "progress", "priority": "critical", "assigned_to": self.user.pk})
        self.assertEqual(BugStatusHistory.objects.count(), 1)

    def test_cannot_assign_bug_to_regular_user_or_invalid_status(self):
        bug = self.bug()
        role(self.user, "Developer")
        for data in [{"status": "resolved", "priority": "low", "assigned_to": self.other.pk}, {"status": "invented", "priority": "low"}]:
            self.assertEqual(self.client.post(reverse("feedback:bug_manage", args=[bug.pk]), data).status_code, 200)
        bug.refresh_from_db()
        self.assertEqual(bug.status, "open")

    def test_developer_and_author_bug_comments_respect_privacy(self):
        bug = self.bug(self.other)
        url = reverse("feedback:bug_comment", args=[bug.pk])
        self.assertEqual(self.client.post(url, {"body": "Не разрешено"}).status_code, 404)
        role(self.user, "Developer")
        response = self.client.post(url, {"body": "Проверим проблему"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Проверим проблему")
        self.assertNotContains(response, "<!doctype")
        self.assertEqual(BugComment.objects.get().author, self.user)

    def test_features_creation_vote_idempotence_and_unique_constraint(self):
        self.client.post(reverse("feedback:feature_create"), {"title": "Новая функция", "description": "Описание", "status": "implemented", "official_response": "Spoof"})
        feature = FeatureRequest.objects.get()
        self.assertEqual(feature.status, "submitted")
        self.assertEqual(feature.official_response, "")
        for _ in range(3):
            response = self.client.post(reverse("feedback:vote", args=[feature.pk]), {"action": "add"}, HTTP_HX_REQUEST="true")
            self.assertContains(response, 'aria-pressed="true"')
        self.assertEqual(FeatureVote.objects.count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FeatureVote.objects.create(feature=feature, user=self.user)
        self.client.post(reverse("feedback:vote", args=[feature.pk]), {"action": "remove"})
        self.assertFalse(FeatureVote.objects.exists())

    def test_feature_comments_official_response_and_status(self):
        feature = self.feature()
        self.client.post(reverse("feedback:feature_comment", args=[feature.pk]), {"body": "Поддерживаю"})
        self.assertEqual(FeatureComment.objects.get().author, self.user)
        url = reverse("feedback:feature_manage", args=[feature.pk])
        self.assertEqual(self.client.post(url, {"status": "planned"}).status_code, 403)
        role(self.user, "Developer")
        self.assertEqual(self.client.post(url, {"status": "planned", "official_response": "Добавим в план"}).status_code, 302)
        self.assertContains(self.client.get(reverse("feedback:feature_detail", args=[feature.pk])), "Добавим в план")

    def test_search_filter_and_feature_popularity_sort(self):
        first = self.feature()
        second = FeatureRequest.objects.create(author=self.other, title="Другое", description="Другое", status="planned")
        FeatureVote.objects.create(feature=first, user=self.user)
        response = self.client.get(reverse("feedback:features"), {"sort": "popular"}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.context["page_obj"][0], first)
        self.assertNotContains(response, "<!doctype")
        response = self.client.get(reverse("feedback:features"), {"status": "planned"})
        self.assertEqual(list(response.context["page_obj"]), [second])
        self.bug(self.other)
        response = self.client.get(reverse("feedback:bugs"), {"mine": "1"})
        self.assertEqual(response.context["page_obj"].paginator.count, 0)

    def test_mutations_require_csrf_and_post(self):
        feature = self.feature()
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        url = reverse("feedback:vote", args=[feature.pk])
        self.assertEqual(client.post(url, {}, HTTP_HX_REQUEST="true").status_code, 403)
        self.assertEqual(self.client.get(url).status_code, 405)
