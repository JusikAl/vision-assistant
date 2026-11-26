# ТЗ №18 — до и после

Обе фазы сняты установленным headless Chromium, в отдельной тестовой PostgreSQL.
Данные QA — 24 публикации, 24 искусственных schema 2 отчёта для проверки интерфейса
и один реальный schema 1 fixture. Это не результаты научного эксперимента и
не содержимое рабочей БД. Рабочая база тестовыми данными не наполнялась.

| Страница | До | После |
| --- | --- | --- |
| Главная | [до](before/home.png) | [после](after/home.png) |
| Сообщество | [до](before/community.png) | [после](after/community.png) |
| Overview | [до](before/overview.png) | [после](after/overview.png) |
| YOLO | [до](before/yolo.png) | [после](after/yolo.png) |
| Устройства | [до](before/devices.png) | [после](after/devices.png) |
| Сессии | [до](before/sessions.png) | [после](after/sessions.png) |
| Импорт | [до](before/import.png) | [после](after/import.png) |
| Форма ошибки | [до](before/bug-form.png) | [после](after/bug-form.png) |
| Предложения | [до](before/features.png) | [после](after/features.png) |
| Профиль | [до](before/profile.png) | [после](after/profile.png) |
| Бета | [до](before/beta.png) | [после](after/beta.png) |
| Скачивание | [до](before/download.png) | [после](after/download.png) |
| Публикация | [до](before/post.png) | [после](after/post.png) |
| Сообщество, 390 px | [до](before/mobile-community.png) | [после](after/mobile-community.png) |
| Overview, 390 px | [до](before/mobile-overview.png) | [после](after/mobile-overview.png) |

Дополнительные состояния:

- [Гость: главная](after/guest-home.png), [вход](after/login.png), [регистрация](after/register.png).
- [Тёмная тема](after/dark-overview.png).
- [320 px: главная](after/mobile-320-home.png), [сообщество](after/mobile-320-community.png).
- [200% текста и высокая контрастность](after/text-200-high-contrast.png).
- [Проверки и измерения до](before/checks.json), [после](after/checks.json).

Матрица 320–1920 px, labels, duplicate IDs, история, темы, меню и workflow-результаты
записаны в checks.json. Экранные дикторы этими скриншотами не проверяются.
