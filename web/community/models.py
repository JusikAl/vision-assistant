from django.conf import settings
from django.db import models


class Post(models.Model):
    class Category(models.TextChoices):
        GENERAL = "general", "Обсуждения"
        ACCESSIBILITY = "accessibility", "Доступность"
        EXPERIENCE = "experience", "Опыт использования"
        BUGS = "bugs", "Ошибки"
        FEATURES = "features", "Предложения"
        BETA = "beta", "Бета-тестирование"
        ANNOUNCEMENTS = "announcements", "Объявления"
        DATASET = "dataset", "Датасеты"

    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title = models.CharField("Заголовок", max_length=160)
    body = models.TextField("Текст", max_length=10000)
    category = models.CharField("Категория", max_length=20, choices=Category.choices, default=Category.GENERAL)
    is_pinned = models.BooleanField("Закреплено", default=False)
    is_hidden = models.BooleanField("Скрыто модератором", default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_pinned", "-created_at", "-pk"]
        permissions = [("moderate_post", "Модерация сообщества"), ("publish_announcement", "Публикация официальных объявлений")]
        indexes = [models.Index(fields=["is_hidden", "category", "created_at"])]

    def __str__(self):
        return self.title


class Comment(models.Model):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL)
    body = models.TextField("Комментарий", max_length=3000)
    is_hidden = models.BooleanField("Скрыто", default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]


class Reaction(models.Model):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="reactions")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["post", "user"], name="one_reaction_per_post")]


class ContentReport(models.Model):
    post = models.ForeignKey(Post, on_delete=models.CASCADE)
    reporter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    reason = models.TextField("Причина жалобы", max_length=2000)
    resolved = models.BooleanField("Рассмотрено", default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["post", "reporter"], name="one_content_report_per_user")]
