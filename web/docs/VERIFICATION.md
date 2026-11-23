# Результаты проверки — 21 ноября 2026

Среда: Windows PowerShell, Python 3.13, Django 5.2.19, PostgreSQL 18,
отдельный кластер loopback:55432. Параметры установки зафиксированы в
`requirements.lock.txt`; браузерная зависимость — в `requirements-dev.txt`.

| Проверка | Результат |
|---|---|
| `manage.py check` | Без замечаний |
| `DJANGO_DEBUG=false; manage.py check --deploy` | Без замечаний |
| `makemigrations --check --dry-run` | No changes detected |
| `migrate --check` | Все миграции применены |
| Миграции в чистой тестовой PostgreSQL | Успешно |
| `manage.py test tests --noinput` | 33 теста, OK |
| `collectstatic --noinput` | Статика собрана и обработана WhiteNoise |
| `pip check` | No broken requirements |
| `tools/smoke_http.py` | Полный HTTP CRUD, PostgreSQL, CSRF, AI fixtures — PASS |
| `tools/smoke_http.py --screenshots` | Chromium desktop/mobile + настоящий HTMX submit — PASS |
| Мобильная страница 390 px | Нет горизонтального переполнения документа |
| FastAPI GET 127.0.0.1:8000/health | Connection refused, сервер не запущен |
| Ollama GET 127.0.0.1:11434/api/tags | Connection refused, сервер не запущен |

Автотесты покрывают регистрацию, уникальность email, PBKDF2, вход/выход, смену
пароля, CSRF, защиту маршрутов, блокировку входа, роль User/Admin, приватные
изображения, MIME/контент/размер/разрешение, удаление файла после commit,
CRUD/владельца/каскады/ограничения PostgreSQL, XSS escaping, фильтры/пагинацию,
HTMX fragments, аналитические агрегаты, сравнение экспериментов, оба AI-контракта,
JPEG VLM, некорректные ответы, HTTP ошибки, timeout, quota и повторный запуск.

Браузерный smoke использует установленный Chromium через CDP с Python
websocket-client. Он не требует Node.js, npm или браузерных JS build tools.
Скриншоты созданы для Landing, Login, Dashboard, Demo, AI Result, History,
Experiments, Analytics, Profile, Register, Django Admin и мобильной Demo. Тестовые аккаунты/данные удаляются
после прогона, серверы smoke останавливаются. Изолированный PostgreSQL остаётся
доступным для запуска пользователем.

**Живой YOLO/Qwen inference не проверен:** текущие сервисы недоступны.
Успешные ответы тестов и скриншотов — явно заданные контрактные фикстуры,
а не измерение качества или времени настоящих моделей. После запуска существующих
FastAPI/Ollama выполните `python tools/smoke_http.py --live-ai` и проверьте свои снимки.

Не выполнялись полный аудит WCAG, нагрузочные испытания и deployment с настоящим
TLS reverse proxy. В интерфейсе есть labels, клавиатурная навигация, focus styles,
aria-live, текстовые таблицы AI-результатов и адаптивная верстка.
