# Скриншоты браузерной проверки

Снимки настоящих Django-страниц, созданные Chromium 21.11.2026.
**AI-данные — контрактные тестовые фикстуры; inference моделей не выполнялся.**
Простой синий снимок используется как синтетический вход HTTP smoke.
Статистика рассчитана из PostgreSQL после записи этих тестовых результатов.
Тестовый аккаунт и его данные удалены после проверки.

| Страница | Скриншот |
|---|---|
| Landing | [landing.png](landing.png) |
| Login | [login.png](login.png) |
| Register | [register.png](register.png) |
| Dashboard | [dashboard.png](dashboard.png) |
| AI Demo | [demo.png](demo.png) |
| Результат и bounding boxes | [ai-result.png](ai-result.png) |
| History | [history.png](history.png) |
| Experiments | [experiments.png](experiments.png) |
| Эксперимент с результатами | [experiment-detail.png](experiment-detail.png) |
| Analytics / сравнение экспериментов | [analytics.png](analytics.png) |
| Admin dashboard | [admin.png](admin.png) |
| Django Admin | [django-admin.png](django-admin.png) |
| Профиль | [profile.png](profile.png) |
| Мобильная Demo, ширина 390 px | [mobile-demo.png](mobile-demo.png) |

Повторная генерация из `web/`: `python tools/smoke_http.py --screenshots`.
Нужны установленный Chrome/Edge и `pip install -r requirements-dev.txt`.
