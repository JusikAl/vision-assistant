from django.contrib.auth import get_user_model
from django.test import Client, override_settings
from django.urls import reverse
from axes.models import AccessAttempt
from .helpers import PlatformTestCase


class AccountsTests(PlatformTestCase):
    def test_registration_email_login_logout_and_profile(self):
        self.client.logout()
        response = self.client.post(reverse("register"), {"username": "new", "email": "New@Example.Test",
            "password1": "New-Research-2026!", "password2": "New-Research-2026!", "is_staff": "on", "is_superuser": "on"})
        self.assertRedirects(response, reverse("dashboard"))
        user = get_user_model().objects.get(email="new@example.test")
        self.assertTrue(user.check_password("New-Research-2026!"))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.groups.filter(name="User").exists())
        self.client.post(reverse("logout"))
        response = self.client.post(reverse("login"), {"username": "NEW@example.test", "password": "New-Research-2026!"})
        self.assertRedirects(response, reverse("dashboard"))
        response = self.client.post(reverse("profile"), {"username": "new", "first_name": "Анна", "last_name": "Иванова", "is_staff": "on"})
        self.assertRedirects(response, reverse("profile"))
        user.refresh_from_db()
        self.assertEqual(user.first_name, "Анна")
        self.assertFalse(user.is_staff)

    def test_duplicate_email_case_insensitive(self):
        self.client.logout()
        response = self.client.post(reverse("register"), {"username": "new", "email": "STUDENT@example.test", "password1": "Strong-Research-2026", "password2": "Strong-Research-2026"})
        self.assertContains(response, "Пользователь с таким email уже существует")

    def test_bad_password_and_lockout(self):
        self.client.logout()
        AccessAttempt.objects.all().delete()
        for _ in range(5):
            response = self.client.post(reverse("login"), {"username": self.user.email, "password": "wrong"})
        self.assertEqual(response.status_code, 429)
        response = self.client.post(reverse("login"), {"username": self.user.email, "password": "Strong-Research-2026"})
        self.assertEqual(response.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_password_rules(self):
        self.client.logout()
        response = self.client.post(reverse("register"), {"username": "new", "email": "new@example.test", "password1": "123", "password2": "123"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username="new").exists())

    def test_guest_pages_and_auth_required(self):
        self.client.logout()
        for name in ["landing", "login", "register"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        for name in ["dashboard", "demo", "history", "experiments", "analytics", "profile", "operations"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 302, name)

    def test_csrf_and_post_only_logout(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(client.post(reverse("profile"), {"username": "changed"}).status_code, 403)
        self.assertEqual(client.get(reverse("logout")).status_code, 405)
        client.get(reverse("profile"))
        response = client.post(reverse("profile"), {"username": "changed", "first_name": "", "last_name": "",
                              "csrfmiddlewaretoken": client.cookies["csrftoken"].value})
        self.assertEqual(response.status_code, 302)

    @override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.PBKDF2PasswordHasher"])
    def test_real_password_storage_uses_django_hashing(self):
        user = get_user_model().objects.create_user(username="hash", email="hash@example.test", password="Secure-Password-2026")
        self.assertTrue(user.password.startswith("pbkdf2_sha256$"))
        self.assertTrue(user.check_password("Secure-Password-2026"))

    def test_password_change(self):
        response = self.client.post(reverse("password_change"), {"old_password": "Strong-Research-2026", "new_password1": "Changed-Research-2026!", "new_password2": "Changed-Research-2026!"})
        self.assertRedirects(response, reverse("profile"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Changed-Research-2026!"))
