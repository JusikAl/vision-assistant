from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.test import Client, override_settings
from django.urls import reverse
from accounts.models import UserProfile
from community.models import Comment, ContentReport, Post, Reaction
from core.models import AuditLog
from .helpers import PlatformTestCase
from .tz17_helpers import role


class CommunityTests(PlatformTestCase):
    def post(self, author=None, **kwargs):
        return Post.objects.create(author=author or self.user, title="Доступность навигации", body="Опыт тестирования", **kwargs)

    def test_public_feed_detail_search_category_sort_and_pagination(self):
        for index in range(17):
            Post.objects.create(author=self.user, title=f"Публикация {index}", body="Обсуждение", category="accessibility" if index == 0 else "general")
        hidden = self.post(is_hidden=True)
        self.client.logout()
        response = self.client.get(reverse("community:index"))
        self.assertEqual(response.context["page_obj"].paginator.count, 17)
        self.assertEqual(len(response.context["page_obj"]), 15)
        response = self.client.get(reverse("community:index"), {"category": "accessibility"}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.context["page_obj"].paginator.count, 1)
        self.assertNotContains(response, "<!doctype")
        self.assertEqual(self.client.get(reverse("community:detail", args=[hidden.pk])).status_code, 404)
        response = self.client.get(reverse("community:index"), {"q": "Публикация 0"})
        self.assertEqual(response.context["page_obj"].paginator.count, 1)

    def test_post_creation_edit_delete_and_server_owned_fields(self):
        response = self.client.post(reverse("community:create"), {"title": "Мой опыт", "body": "Описание", "category": "general", "author": self.other.pk, "is_pinned": "on"})
        post = Post.objects.get()
        self.assertRedirects(response, reverse("community:detail", args=[post.pk]))
        self.assertEqual(post.author, self.user)
        self.assertFalse(post.is_pinned)
        self.client.post(reverse("community:edit", args=[post.pk]), {"title": "Обновлённый опыт", "body": "Обновление", "category": "experience"})
        post.refresh_from_db()
        self.assertEqual(post.title, "Обновлённый опыт")
        self.client.post(reverse("community:delete", args=[post.pk]))
        self.assertFalse(Post.objects.exists())
        self.assertTrue(AuditLog.objects.filter(action="social.post.delete").exists())

    def test_cannot_edit_delete_or_impersonate_another_author(self):
        post = self.post(self.other)
        for name in ["community:edit", "community:delete"]:
            self.assertEqual(self.client.post(reverse(name, args=[post.pk]), {"title": "Spoof", "body": "Spoof", "category": "general"}).status_code, 404)
        self.assertEqual(Post.objects.get().title, post.title)

    def test_official_announcements_require_permission(self):
        data = {"title": "Поддельное объявление", "body": "Текст", "category": "announcements"}
        self.assertEqual(self.client.post(reverse("community:create"), data).status_code, 200)
        self.assertFalse(Post.objects.exists())
        role(self.user, "Developer")
        self.assertEqual(self.client.post(reverse("community:create"), data).status_code, 302)
        self.assertEqual(Post.objects.get().category, "announcements")

    def test_comments_replies_and_cannot_reply_across_posts(self):
        post = self.post()
        other_post = self.post(self.other)
        foreign = Comment.objects.create(post=other_post, author=self.other, body="Чужой комментарий")
        response = self.client.post(reverse("community:comment", args=[post.pk]), {"body": "Первый комментарий"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Первый комментарий")
        self.assertNotContains(response, "<!doctype")
        first = Comment.objects.get(post=post)
        self.client.post(reverse("community:comment", args=[post.pk]), {"body": "Ответ", "parent": first.pk})
        self.assertTrue(Comment.objects.filter(parent=first, post=post).exists())
        response = self.client.post(reverse("community:comment", args=[post.pk]), {"body": "Запрещено", "parent": foreign.pk})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Comment.objects.filter(body="Запрещено").exists())

    def test_comment_deletion_checks_ownership_and_moderation(self):
        post = self.post()
        item = Comment.objects.create(post=post, author=self.other, body="Комментарий")
        self.assertEqual(self.client.post(reverse("community:delete_comment", args=[item.pk])).status_code, 403)
        role(self.user, "Admin")
        self.assertEqual(self.client.post(reverse("community:delete_comment", args=[item.pk])).status_code, 302)
        self.assertFalse(Comment.objects.filter(pk=item.pk).exists())

    def test_reaction_add_is_idempotent_remove_and_database_constraint(self):
        post = self.post()
        for _ in range(2):
            response = self.client.post(reverse("community:react", args=[post.pk]), {"action": "add"}, HTTP_HX_REQUEST="true")
            self.assertContains(response, 'aria-pressed="true"')
        self.assertEqual(Reaction.objects.count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Reaction.objects.create(post=post, user=self.user)
        self.client.post(reverse("community:react", args=[post.pk]), {"action": "remove"})
        self.assertEqual(Reaction.objects.count(), 0)

    def test_moderation_pin_hide_and_content_reports(self):
        post = self.post()
        self.client.post(reverse("community:report", args=[post.pk]), {"reason": "Проверка модерации"})
        self.client.post(reverse("community:report", args=[post.pk]), {"reason": "Повтор"})
        self.assertEqual(ContentReport.objects.count(), 1)
        self.assertEqual(self.client.post(reverse("community:moderate", args=[post.pk]), {"is_hidden": "on"}).status_code, 403)
        role(self.user, "Admin")
        self.client.post(reverse("community:moderate", args=[post.pk]), {"is_hidden": "on", "is_pinned": "on"})
        post.refresh_from_db()
        self.assertTrue(post.is_hidden)
        self.assertTrue(post.is_pinned)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("community:detail", args=[post.pk])).status_code, 404)

    @override_settings(SOCIAL_ACTIONS_PER_HOUR=1)
    def test_spam_limit_is_persistent_and_not_bypassed_by_deleting_post(self):
        data = {"title": "Один", "body": "Текст", "category": "general"}
        self.client.post(reverse("community:create"), data)
        post = Post.objects.get()
        self.client.post(reverse("community:delete", args=[post.pk]))
        response = self.client.post(reverse("community:create"), data)
        self.assertContains(response, "Лимит действий")
        self.assertFalse(Post.objects.exists())

    def test_user_content_is_escaped_for_posts_and_comments(self):
        post = Post.objects.create(author=self.user, title="<script>bad()</script>", body="<img src=x onerror=bad()>")
        Comment.objects.create(post=post, author=self.user, body="<script>bad()</script>")
        response = self.client.get(reverse("community:detail", args=[post.pk]))
        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, "<script>bad()")
        self.assertNotContains(response, "<img src=x")

    def test_csrf_and_post_only_mutations_include_htmx(self):
        post = self.post()
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        for name in ["community:comment", "community:react", "community:moderate"]:
            self.assertEqual(client.post(reverse(name, args=[post.pk]), {"body": "Test"}, HTTP_HX_REQUEST="true").status_code, 403)
        self.assertEqual(self.client.get(reverse("community:react", args=[post.pk])).status_code, 405)

    def test_public_profile_does_not_publish_email_or_private_activity(self):
        UserProfile.objects.create(user=self.user, display_name="Тестировщик", biography="О проекте", show_activity=False)
        self.post()
        self.client.logout()
        response = self.client.get(reverse("community:member", args=[self.user.username]))
        self.assertContains(response, "Тестировщик")
        self.assertNotContains(response, self.user.email)
        self.assertNotContains(response, "Доступность навигации")
        UserProfile.objects.filter(user=self.user).update(show_activity=True)
        self.assertContains(self.client.get(reverse("community:member", args=[self.user.username])), "Доступность навигации")

    def test_profiles_edit_without_role_escalation(self):
        response = self.client.post(reverse("profile"), {"username": self.user.username, "first_name": "", "last_name": "", "display_name": "Navi Tester", "biography": "Привет", "show_activity": "on", "groups": Group.objects.get(name="Admin").pk})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(UserProfile.objects.get(user=self.user).display_name, "Navi Tester")
        self.assertFalse(self.user.groups.filter(name="Admin").exists())
