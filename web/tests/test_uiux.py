from unittest.mock import patch
from django.contrib.auth.models import Group
from django.test import RequestFactory, override_settings
from django.urls import reverse
from accounts.models import UserProfile
from community.models import Comment, Post
from core import errors
from feedback.models import BugReport, FeatureRequest, FeatureVote
from releases.models import AppRelease
from reports.importer import import_report
from .helpers import PlatformTestCase
from .tz17_helpers import json_file, role, schema2


class RedesignTests(PlatformTestCase):
    def test_public_navigation_is_grouped_and_role_tools_are_not_public(self):
        self.client.logout()
        response = self.client.get(reverse("landing"))
        for label in ["Главная", "Сообщество", "Скачать", "Поддержка", "Доступность"]:
            self.assertContains(response, label)
        self.assertNotContains(response, 'id="developer-sidebar"')
        self.assertNotContains(response, "Панель разработчика")
        self.assertContains(response, reverse("download"))
        self.assertContains(response, "не заменяет белую трость")

    def test_user_tester_developer_admin_navigation_and_permissions(self):
        response = self.client.get(reverse("profile"))
        self.assertNotContains(response, 'id="my-reports"')
        self.assertNotContains(response, "Панель разработчика")
        role(self.user, "Tester")
        response = self.client.get(reverse("profile"))
        self.assertContains(response, 'id="my-reports"')
        self.assertContains(response, reverse("reports:import"))
        self.assertEqual(self.client.get(reverse("analytics")).status_code, 403)
        role(self.user, "Developer")
        self.assertContains(self.client.get(reverse("analytics")), 'id="developer-sidebar"')
        self.assertNotContains(self.client.get(reverse("community:index")), 'id="developer-sidebar"')
        self.user.is_staff = True
        self.user.save()
        role(self.user, "Admin")
        self.assertContains(self.client.get(reverse("profile")), reverse("admin:index"))

    def test_home_shows_only_public_posts_and_published_releases(self):
        Post.objects.create(author=self.user, title="Публичная тема", body="Текст")
        Post.objects.create(author=self.user, title="Скрытая тема", body="Текст", is_hidden=True)
        BugReport.objects.create(author=self.user, title="PRIVATE BUG TITLE", description="PRIVATE BUG CONTENT")
        import_report(json_file(), self.user)
        self.client.logout()
        response = self.client.get(reverse("landing"))
        self.assertContains(response, "Публичная тема")
        for secret in ["Скрытая тема", "PRIVATE BUG TITLE", "PRIVATE BUG CONTENT", self.user.email]:
            self.assertNotContains(response, secret)
        self.assertContains(response, "ещё не опубликована")

    def test_minimal_bug_form_keeps_optional_details_and_private_default(self):
        response = self.client.get(reverse("feedback:bug_create"))
        self.assertContains(response, "Дополнительные сведения — необязательно")
        self.assertContains(response, "Приватно по умолчанию")
        response = self.client.post(reverse("feedback:bug_create"), {"title": "Проблема", "description": "Что произошло", "is_private": "on"}, follow=True)
        self.assertContains(response, "Обращение №")
        bug = BugReport.objects.get()
        self.assertTrue(bug.is_private)
        self.assertEqual((bug.priority, bug.category), ("medium", "other"))
        self.assertEqual(bug.status, "open")

    def test_invalid_forms_keep_text_and_associate_errors_with_fields(self):
        response = self.client.post(reverse("community:create"), {"category": "general", "title": "Сохранённый текст", "body": ""})
        self.assertContains(response, "Сохранённый текст")
        self.assertContains(response, 'id="form-errors"')
        self.assertContains(response, 'aria-invalid="true"')
        self.assertContains(response, 'id_body_errors')
        self.assertContains(response, "Отмена")

    def test_analytics_filters_push_url_and_history_restore_returns_full_page(self):
        role(self.user, "Developer")
        for name in ["analytics", "test_sessions", "community:index", "feedback:features"]:
            response = self.client.get(reverse(name), {"app": "missing"}, HTTP_HX_REQUEST="true")
            self.assertNotContains(response, "<!doctype")
            self.assertContains(response, 'hx-push-url="true"')
            response = self.client.get(reverse(name), HTTP_HX_REQUEST="true", HTTP_HX_HISTORY_RESTORE_REQUEST="true")
            self.assertContains(response, "<!doctype")
            self.assertContains(response, 'id="main"')

    def test_device_picker_is_authorized_and_keeps_selection(self):
        own = schema2("own")
        own["device"]["model"] = "Own Phone"
        foreign = schema2("foreign")
        foreign["device"]["model"] = "Foreign Secret Phone"
        import_report(json_file(own), self.user)
        import_report(json_file(foreign), self.other)
        from django.contrib.auth.models import Permission
        self.user.user_permissions.add(Permission.objects.get(codename="view_analytics"))
        response = self.client.get(reverse("device_analytics"))
        self.assertContains(response, "Own Phone")
        self.assertNotContains(response, "Foreign Secret Phone")
        self.assertContains(response, "data-device-choice")

    def test_my_reports_filter_does_not_show_other_users_reports_for_developer(self):
        import_report(json_file(), self.other)
        role(self.user, "Developer")
        self.assertEqual(self.client.get(reverse("reports:index")).context["page_obj"].paginator.count, 1)
        self.assertEqual(self.client.get(reverse("reports:index"), {"mine": "1"}).context["page_obj"].paginator.count, 0)

    def test_reply_shortcut_is_server_validated_and_new_comment_is_visible(self):
        post = Post.objects.create(author=self.user, title="Тема", body="Текст")
        Comment.objects.bulk_create([Comment(post=post, author=self.user, body=f"Комментарий {i}") for i in range(21)])
        parent = post.comments.first()
        response = self.client.get(reverse("community:detail", args=[post.pk]), {"reply": parent.pk})
        self.assertContains(response, 'name="parent" value="' + str(parent.pk) + '"')
        response = self.client.post(reverse("community:comment", args=[post.pk]), {"body": "Последний ответ", "parent": parent.pk}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Последний ответ")
        self.assertEqual(response.context["page_obj"].number, 2)

    def test_hidden_parent_comment_text_does_not_leak_in_reply_context(self):
        post = Post.objects.create(author=self.user, title="Тема", body="Текст")
        parent = Comment.objects.create(post=post, author=self.user, body="HIDDEN-MODERATION-CONTENT", is_hidden=True)
        Comment.objects.create(post=post, author=self.user, parent=parent, body="Ответ")
        self.client.logout()
        self.assertNotContains(self.client.get(reverse("community:detail", args=[post.pk])), "HIDDEN-MODERATION-CONTENT")

    def test_feature_counts_use_distinct_aggregates(self):
        from feedback.models import FeatureComment
        item = FeatureRequest.objects.create(author=self.user, title="Идея", description="Описание")
        FeatureVote.objects.create(feature=item, user=self.user)
        FeatureVote.objects.create(feature=item, user=self.other)
        for _ in range(3):
            FeatureComment.objects.create(feature=item, author=self.user, body="Комментарий")
        response = self.client.get(reverse("feedback:features"))
        row = response.context["page_obj"][0]
        self.assertEqual((row.vote_count, row.comment_count), (2, 3))

    def test_import_result_has_available_metrics_and_no_traceback(self):
        role(self.user, "Tester")
        response = self.client.post(reverse("reports:import"), {"report": json_file(), "consent": "on"}, HTTP_HX_REQUEST="true")
        for text in ["Отчёт импортирован", "Результат обработки", "0.1.0-beta.1", "Доступные метрики"]:
            self.assertContains(response, text)
        self.assertNotContains(response, "Traceback")

    @override_settings(DEBUG=False)
    def test_error_handlers_keep_codes_and_hide_exception_details(self):
        request = RequestFactory().get("/missing/")
        from django.contrib.auth.models import AnonymousUser
        request.user = AnonymousUser()
        for code, handler in [(400, errors.bad_request), (403, errors.forbidden), (404, errors.not_found)]:
            response = handler(request, Exception("PRIVATE SQL DETAILS"))
            self.assertEqual(response.status_code, code)
            self.assertNotIn(b"PRIVATE SQL DETAILS", response.content)
        self.assertEqual(errors.server_error(request).status_code, 500)
        self.assertEqual(self.client.get("/missing-page/").status_code, 404)

    def test_preferences_controls_are_labelled_and_client_only(self):
        response = self.client.get(reverse("landing"))
        for name in ["preference-text", "preference-theme", "preference-contrast", "preference-motion"]:
            self.assertContains(response, 'for="' + name + '"')
        self.assertContains(response, 'aria-labelledby="preferences-title"')
        self.assertContains(response, "preferences.js")

    def test_public_pages_do_not_eagerly_load_chart_library(self):
        response = self.client.get(reverse("community:index"))
        self.assertContains(response, 'data-library-url="/static/vendor/chart.umd.min.js"')
        self.assertNotContains(response, 'src="/static/vendor/chart.umd.min.js"')

    def test_feed_previews_do_not_add_queries_per_post(self):
        for index in range(18):
            Post.objects.create(author=self.user, title=f"Тема {index}", body="Большой текст " * 500)
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.client.get(reverse("community:index"))
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["page_obj"].paginator.count, 18)
        self.assertLessEqual(len(captured), 8)

    @patch("services.ai_client.AIClient.detect", side_effect=RuntimeError("AI unavailable"))
    def test_social_and_analytics_do_not_call_ai(self, inference):
        role(self.user, "Developer")
        for name in ["landing", "community:index", "analytics", "feedback:bugs", "reports:index"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        inference.assert_not_called()
