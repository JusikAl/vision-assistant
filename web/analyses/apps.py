from django.apps import AppConfig


class AnalysesConfig(AppConfig):
    name = "analyses"
    verbose_name = "AI-анализ"

    def ready(self):
        from . import signals  # noqa: F401
