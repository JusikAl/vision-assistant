from django.urls import reverse

WORKSPACE = {"dashboard", "demo", "history", "analysis_detail", "image_detail", "image_analytics",
             "analytics", "yolo_analytics", "device_analytics", "test_sessions", "test_session_detail",
             "experiments", "experiment_detail", "experiment_create", "experiment_edit", "operations"}
LABELS = {"dashboard": "Мой кабинет", "demo": "Анализ изображения", "history": "История анализов",
          "image_analytics": "Аналитика изображений", "analytics": "Обзор аналитики", "yolo_analytics": "Компьютерное зрение",
          "device_analytics": "Сравнение устройств", "test_sessions": "Тестовые сессии", "test_session_detail": "Техническая сессия",
          "profile": "Мой профиль", "login": "Вход", "register": "Регистрация", "beta": "Бета-тестирование",
          "download": "Скачать приложение", "beta_apply": "Заявка на тестирование", "support": "Помощь и поддержка",
          "experiments": "Эксперименты", "operations": "Управление платформой"}


EXTENDED_LABELS = {"depth_analytics": "Depth Analytics", "safety_analytics": "Safety Analytics", "scene_analytics": "Smart Scene Analyzer",
                   "tts_analytics": "TTS Analytics", "wake_word_analytics": "Wake Word Analytics", "asr_analytics": "ASR Analytics",
                   "vlm_analytics": "VLM Analytics", "version_comparison": "Сравнение версий", "analytics_export": "Экспорт аналитики"}
WORKSPACE.update(EXTENDED_LABELS)
LABELS.update(EXTENDED_LABELS)


def navigation(request):
    match = request.resolver_match
    name = match.url_name if match else ""
    namespace = match.namespace if match else ""
    section = {"community": "Сообщество", "feedback": "Обратная связь", "reports": "Технические отчёты", "releases": "Версии приложения", "donations": "Помощь и поддержка"}.get(namespace, "")
    label = LABELS.get(name, section or "NaviSense")
    if namespace:
        label = {"community": {"index": "Сообщество", "detail": "Публикация", "create": "Новая публикация", "edit": "Редактирование публикации", "member": "Профиль участника"},
                 "feedback": {"bugs": "Сообщения об ошибках", "features": "Предложения", "bug_create": "Новое обращение", "feature_create": "Новое предложение", "bug_detail": "Обращение", "feature_detail": "Предложение"},
                 "reports": {"index": "Технические отчёты", "import": "Импорт отчёта", "detail": "Технический отчёт"},
                 "releases": {"index": "Версии приложения", "detail": "Описание выпуска"},
                 "donations": {"status": "Статус пожертвования"}}.get(namespace, {}).get(name, label)
    crumbs = [{"label": "Главная", "url": reverse("landing")}]
    if section and label != section:
        destination = {"community": "community:index", "feedback": "feedback:bugs", "reports": "reports:index", "releases": "releases:index", "donations": "support"}[namespace]
        crumbs.append({"label": section, "url": reverse(destination)})
    context = {"workspace_page": name in WORKSPACE or namespace == "reports", "page_label": label,
               "breadcrumbs": crumbs, "is_home": name == "landing", "current_url_name": name}
    if context["workspace_page"] and request.user.has_perm("reports.view_analytics"):
        from analytics.extended import section_links
        from analytics.forms import COMMON_FILTERS
        context["analytics_navigation"] = section_links(request.GET)
        context["analytics_filter_keys"] = ",".join(sorted(COMMON_FILTERS))
    return context
