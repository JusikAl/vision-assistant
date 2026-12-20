# AI Navigation Assistant — University Vision Lab

## 3D и анимации на главной

- **3D-сцена** в первом экране (`static/js/scene3d.js`, чистый WebGL без
  библиотек): улица с человеком, автомобилем, лестницей, конусом, деревом и
  столбом; поле зрения камеры телефона качается, найденные объекты получают
  3D-рамку и подпись с расстоянием, а внизу появляется фраза, как её сказало бы
  приложение. Сцену можно вращать мышью или пальцем и кнопками ↺ ↻, анимацию —
  остановить. Цвета берутся из темы сайта (светлая, тёмная, контрастная).
  Без WebGL остаётся прежняя иллюстрация телефона.
- **Анимации** (`static/js/motion.js`, `css/app.css`): появление заголовка,
  подчёркивание «что рядом», «эквалайзер» голоса, плавное появление блоков при
  прокрутке, рисующаяся линия шагов «Как работает» и 3D-наклон карточек под
  курсором (`data-reveal`, `data-reveal-group`, `data-tilt`).
- Всё это выключается настройкой «Уменьшить анимации» и системной
  `prefers-reduced-motion`: сцена рисуется неподвижно, блоки видны сразу.
  Скрипты подключаются как файлы, CSP (`'self'`) не менялась. Проверки —
  `tests/test_motion.py`.

## NaviSense Web — ТЗ №18

Обновлены публичная навигация, главная, сообщество, формы, профиль и аналитика.
Добавлены локальные настройки доступности, системная/светлая/тёмная темы,
история HTMX-фильтров и мобильная панель разработчика. Новых зависимостей и
миграций нет. После обновления выполните collectstatic и перезапустите сервер.

[Отчёт UI/UX и QA](docs/TZ18_REPORT.md) ·
[До/после](docs/screenshots/tz18/README.md) ·
[Ручные проверки NVDA/TalkBack и mobile](docs/TZ18_MANUAL_QA.md).

## NaviSense Web — ТЗ №17

Расширены существующие Django-приложения: приватный импорт мобильных JSON,
AI/YOLO/Device Analytics, Chart.js локально, сообщество, Bug Reports,
Feature Requests, релизы и бета-тестирование. Python-зависимости сохранены.

После обновления выполните `python tools/backup_database.py`, `python manage.py migrate`
и `python manage.py collectstatic --noinput` в существующем окружении `web/.venv`.
Новые точки входа: `/community/`, `/reports/`, `/analytics/`, `/bugs/`, `/features/`, `/beta/`.
Импорт требует Tester, общая аналитика — Developer; роли выдаются через Django Admin.
Персональная аналитика изображений сохранена на `/analytics/images/`.

[Итоговый отчёт, миграции, маршруты и проверки](docs/TZ17_REPORT.md) ·
[Контракт импорта и ограничения реальных отчётов](docs/REPORT_FORMAT.md) ·
[Скриншоты](docs/screenshots/tz17/README.md).

Полноценная самостоятельная платформа в `web/`: **Django 5.2 LTS + PostgreSQL +
Django Templates + Bootstrap 5 + HTMX + Vanilla JavaScript**. AI вызывается через
существующий FastAPI. Node.js/npm/React/Vite/Next.js не используются.
Flutter, Android, SafetyService, Vosk, OpenWakeWord и модели не изменены.

## Запуск на этой машине — Windows PowerShell

Уже созданы `.venv` с Python 3.13, случайные секреты в игнорируемом `.env` и
отдельный локальный кластер PostgreSQL 18 на **127.0.0.1:55432**. Существующая
служба PostgreSQL на 5432 не менялась. Миграции применены.

```powershell
Set-Location D:\Dart\flutter\camera\web
.\.venv\Scripts\python.exe tools\init_postgres.py
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8001
```

Откройте **http://127.0.0.1:8001/** и зарегистрируйтесь. Сайт, CRUD и аналитика
работают без AI-сервера. Для успешного анализа запустите существующий FastAPI и
Ollama привычным для backend способом. При недоступности AI сохраняется понятная
ошибка анализа. Приложение не выдаёт фиктивные результаты вместо настоящих.

Создание администратора в другом окне PowerShell:

```powershell
Set-Location D:\Dart\flutter\camera\web
.\.venv\Scripts\python.exe manage.py createsuperuser
```

Вход по email: `/accounts/login/`. Панели: `/operations/` и `/admin/`.
Предустановленного пароля администратора нет.

## Установка с чистого checkout

Нужны Python 3.13+ и PostgreSQL 14+ с Command Line Tools. Проверены Python 3.13
и PostgreSQL 18. Активация окружения и изменение ExecutionPolicy не нужны.

```powershell
Set-Location D:\Dart\flutter\camera\web
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe tools\init_postgres.py
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py collectstatic --noinput
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8001
```

`requirements.lock.txt` фиксирует проверенные версии, `requirements.txt` —
допустимые диапазоны. Bootstrap/HTMX уже сохранены в `static/vendor/`, браузеру
не нужен CDN. Лицензии и SHA256SUMS включены; повторная загрузка тех же версий:
`python tools/fetch_vendor.py`.

### Отдельная локальная PostgreSQL

`tools/init_postgres.py` использует установленные бинарные файлы PostgreSQL и
создаёт только `web/.postgres-local/`. Кластер слушает loopback, использует SCRAM,
случайные пароли, отдельную роль и базу `ai_navigation_web`. Права администратора
Windows не нужны. Роль приложения не является суперпользователем PostgreSQL;
право `CREATEDB` нужно для тестовой БД. Helper не перезаписывает существующий `.env`
при первой инициализации и повторно запускает уже созданный кластер.

Другой путь/порт при первом запуске; тот же порт передавайте и при последующих:

```powershell
.\.venv\Scripts\python.exe tools\init_postgres.py --bin 'C:\Program Files\PostgreSQL\18\bin' --port 55433
```

Остановка только этого кластера:

```powershell
.\.venv\Scripts\python.exe tools\init_postgres.py --stop
```

### Подключение к своей PostgreSQL вместо helper

Создайте отдельные роль/базу в существующей службе; пароль администратора
PostgreSQL вводится интерактивно. Эти команды не создают таблицы: их создаёт Django.

```powershell
$env:Path = 'C:\Program Files\PostgreSQL\18\bin;' + $env:Path
psql -h 127.0.0.1 -p 5432 -U postgres -W -d postgres
```

```sql
CREATE ROLE ai_navigation_web LOGIN CREATEDB;
\password ai_navigation_web
CREATE DATABASE ai_navigation_web OWNER ai_navigation_web;
\q
```

Для чистой установки без существующего `.env`:

```powershell
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -c 'import secrets; print(secrets.token_urlsafe(64))'
notepad .env
```

Задайте сгенерированный `DJANGO_SECRET_KEY`, реквизиты роли и `POSTGRES_PORT=5432`,
затем выполните `manage.py migrate`. Сайт загружает **только `web/.env`**.
В production снимите `CREATEDB`; для тестов используйте отдельную роль с этим правом.

### Если инструменты отсутствуют

PostgreSQL устанавливается через [официальный Windows installer](https://www.postgresql.org/download/windows/)
с компонентами Server и Command Line Tools. Python — через установщик Python 3.13
с python.org. Проверка и установка зависимостей:

```powershell
py -3.13 --version
& 'C:\Program Files\PostgreSQL\18\bin\postgres.exe' --version
& 'C:\Program Files\PostgreSQL\18\bin\pg_isready.exe' -h 127.0.0.1 -p 55432
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
```

На проверенной машине `psql` отсутствовал в PATH, но установлен в указанной папке.
Docker CLI установлен, однако Docker Desktop engine не запущен: named pipe
`dockerDesktopLinuxEngine` не найден. Docker для нативного запуска сайта не нужен.
SQLite не используется ни в приложении, ни в тестах.

## Переменные окружения

| Переменная | Значение/назначение |
|---|---|
| `DJANGO_SECRET_KEY` | Обязательный случайный секрет, минимум 32 символа |
| `DJANGO_DEBUG` | `true` только локально, по умолчанию `false` |
| `DJANGO_ALLOWED_HOSTS` | Разрешённые хосты через запятую |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Доверенные origin с протоколом и портом |
| `POSTGRES_DB/USER/PASSWORD/HOST/PORT` | Только PostgreSQL, без fallback |
| `POSTGRES_SSLMODE` | `prefer` локально, согласно требованиям сервера в production |
| `AI_BASE_URL` | Доверенный FastAPI, по умолчанию `http://127.0.0.1:8000` |
| `AI_TIMEOUT_SECONDS` | По умолчанию 60 секунд на каждую модель |
| `AI_REQUESTS_PER_MINUTE` | По умолчанию 6 на пользователя |
| `PROJECT_REPOSITORY_URL` | Необязательная ссылка на репозиторий команды |
| `PROJECT_CONTACT_EMAIL` | Необязательный контакт команды |
| `ANTHROPIC_API_KEY` | Необязательно: облачное описание снимков для мобильного приложения |
| `CLOUD_VLM_MODEL`, `CLOUD_VLM_EFFORT` | По умолчанию `claude-opus-5-5` и `low` |
| `CLOUD_VLM_TIMEOUT_SECONDS` | По умолчанию 25 секунд (приложение ждёт 30) |
| `CLOUD_VLM_PER_MINUTE` / `_PER_DAY` | Лимит описаний на пользователя, по умолчанию 4 / 150 |
| `DGIS_API_KEY`, `DGIS_WALK_TRANSPORT` | Необязательно: поиск мест и пешеходные маршруты 2GIS для приложения |
| `MAPS_PER_MINUTE` / `_PER_DAY` | Лимит запросов к картам на пользователя, по умолчанию 20 / 300 |

Переменные процесса имеют приоритет над `.env`. Пользователь не задаёт AI URL.

## Страницы и роли

| URL | Возможности |
|---|---|
| `/` | Landing, технологии и опубликованные результаты |
| `/accounts/register/`, `/accounts/login/` | Регистрация и вход по email |
| `/accounts/logout/` | Выход только POST + CSRF |
| `/profile/`, `/profile/password/` | Профиль, дата регистрации, статистика, смена пароля |
| `/dashboard/` | Статистика, последние результаты, проверка AI |
| `/demo/`, `/images/<uuid>/` | Загрузка, приватные файлы, параметры и запуск анализа |
| `/history/` | Модель/дата/статус, пагинация, повторный анализ |
| `/analyses/<uuid>/` | YOLO bbox, русское VLM-описание, заметки, удаление |
| `/experiments/` | CRUD, привязка нескольких результатов и снимков через анализы |
| `/analytics/` | SVG активности, классы, модели, ошибки, время, сравнение экспериментов |
| `/operations/`, `/admin/` | Общая аналитика, пользователи, роли, блокировки, публикации, аудит |
| `/public/<uuid>/` | Опубликованный результат без исходного снимка и личных заметок |

Группы `User`/`Admin` и разрешения создаются идемпотентно при `migrate` через
`post_migrate`. Регистрация назначает `User`. Admin — активный `is_staff` с группой
`Admin`, либо суперпользователь. Для назначения Admin через Django Admin включите
**оба**: «Статус персонала» и группу `Admin`. Admin управляет обычными аккаунтами,
но не может выдать `is_superuser`, произвольные permissions или менять суперпользователей.

User видит свои записи; Admin — все записи и общую аналитику. Публикация доступна
в Django Admin; приватный файл остаётся закрытым. CRUD результатов меняет заметки,
а исходные AI-предсказания сохраняются без редактирования.

## AI-интеграция

Отдельный адаптер: `services/ai_client.py`. В Django нет импортов Torch/YOLO/Ollama.

| Existing FastAPI | Контракт |
|---|---|
| `GET /health` | `status=ok`, имя YOLO-модели, устройство |
| `POST /detect` | multipart **`file`**; ответ `detections[].class_name/confidence/bbox`, размеры, время |
| `POST /vlm/describe` | multipart **`image`** JPEG, `question`, UUID `request_id`, timezone-aware `captured_at` |

VLM JPEG уменьшается до стороны 768 px и лимита 768 КиБ. Ответ VLM проверяется
на request ID, `status=success`, модель `qwen3-vl:2b-instruct`, русское описание
до 600 символов. YOLO bbox хранится как **xyxy в пикселях**, начало сверху слева;
SVG viewBox соответствует размерам ответа. Confidence, координаты, размеры,
конечность чисел и JSON проверяются до сохранения. Текущий `/detect` не возвращает
версию модели — поле остаётся пустым; checkpoint показывается проверкой `/health`.

Таймауты, HTTP-ошибки, занятость, недоступность и некорректные ответы сохраняются
как ошибка анализа. Внутренние тела ошибок FastAPI пользователю не передаются.
HTTP redirects и proxy environment отключены, ответ ограничен 2 МиБ.
`/health` не подтверждает готовность Ollama: её проверяет реальный VLM-запрос.

Режим обеих моделей создаёт два отдельных Analysis и выполняется последовательно.
HTMX обновляет результаты без перезагрузки. Запрос может занять до двух таймаутов.
Если процесс Django остановить во время inference, запись может остаться
«Выполняется»: создайте новый запрос кнопкой «Повторить». Очередь фоновых задач
не входит в этот проект. Не выставляйте FastAPI/Ollama в публичную сеть.

## API для мобильного приложения

Само приложение не содержит ключей Claude и 2GIS: облачные запросы идут через
сайт (`mobile_api`). Если пользователь ввёл в приложении свой ключ 2GIS, места и
маршруты работают без сайта. Пользователь с правом «mobile_api | Может пользоваться
облачными функциями приложения» (выдаётся в админке пользователю или группе)
создаёт в профиле ключ устройства (до 5 действующих). Ключ показывается один
раз; в базе хранится только SHA-256. Отозвать ключ можно в профиле или в
админке. Каждое обращение пишется в `ApiCall`, лимиты считаются по пользователю
по всем его устройствам.

| Endpoint (заголовок `Authorization: Bearer navi_…`) | Что делает |
|---|---|
| `GET /api/mobile/v1/status/` | какие облачные функции настроены |
| `POST /api/mobile/v1/describe/` | multipart `task` (`describe`/`read`/`bus`) и `image` JPEG до 2 МиБ → Claude |
| `POST /api/mobile/v1/places/` | JSON `{q, lat, lon, radius}` → 2GIS Places (только имя, адрес, координаты) |
| `POST /api/mobile/v1/route/` | JSON `{from:{lat,lon}, to:{lat,lon}}` до 20 км → 2GIS Routing |

Ошибки — JSON `{"error": "<код>"}`: 401 `invalid_token`, 403 `not_allowed`,
429 `rate_limited` (с `Retry-After`), 422 `refusal`, 503 `not_configured` /
`server_key_rejected`, 504 `timeout`.

## Безопасность и хранение

- Django Authentication, PBKDF2, валидаторы паролей, CSRF и ORM; email уникален
  без учёта регистра также на уровне PostgreSQL.
- django-axes блокирует email/IP на 15 минут после 5 неудачных входов;
  администратор может выполнить `python manage.py axes_reset`.
- Квота AI резервируется в короткой транзакции с `select_for_update` по пользователю,
  общей для процессов. Удаление результата не сбрасывает квоту: считается AuditLog.
- JPEG/PNG до 10 МиБ, 20 Мп, сторона до 8192 px. Проверяются исходный MIME,
  расширение, формат и декодирование; файл перекодируется с нормализацией EXIF
  и удалением метаданных/приписанного содержимого.
- `media/private/` использует случайные имена; публичного `/media/` нет.
  Выдача — только через owner/Admin view, `Cache-Control: private, no-store`.
- При удалении снимка каскадно удаляются результаты и связи, файл — после commit.
  Удаление эксперимента сохраняет анализы/снимки. Формы не принимают владельца/роль.
- Действия и AI-запросы пишутся в AuditLog; журнал не редактируется через Admin.
- Заголовок `Content-Security-Policy` (`core/csp.py`): скрипты и стили только
  с этого сайта, без inline-кода; `frame-ancestors 'none'`. Страницы с формой
  пожертвования разрешают переход на https-страницу оплаты FreedomPay.
  `tests/test_csp.py` следит, чтобы в шаблонах не появлялись `style=`,
  inline-`<script>` и `on…=`.

## Проверки и скриншоты

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py migrate --check
.\.venv\Scripts\python.exe manage.py showmigrations
.\.venv\Scripts\python.exe manage.py test tests --noinput
.\.venv\Scripts\python.exe tools\smoke_http.py
```

Тесты используют настоящую отдельную PostgreSQL `test_<POSTGRES_DB>` и временное
файловое хранилище. Требуется `CREATEDB`. Результат: **33 теста прошли**.

`smoke_http.py` запускает временный Django HTTP-сервер и явные HTTP-заглушки AI.
Он проходит весь CRUD, авторизацию, CSRF, AI-контракты и аналитику на PostgreSQL.
Создаёт случайный аккаунт в рабочей БД и в `finally` удаляет только его данные,
останавливает свои серверы. AuditLog остаётся с пустым actor. Лог — в игнорируемом
`test-artifacts/http-smoke.log`. Для настоящего inference при запущенных сервисах:

```powershell
.\.venv\Scripts\python.exe tools\smoke_http.py --live-ai
```

Для браузерной проверки и обновления скриншотов нужен установленный Chrome/Edge
и дополнительная Python-зависимость; Node.js не используется:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe tools\smoke_http.py --screenshots
```

Chromium проверяет настоящий HTMX submit и мобильную ширину 390 px. Скриншоты
находятся в [docs/screenshots/](docs/screenshots/README.md). Они показывают
**контрактные тестовые данные**, а не результаты реального inference.

Отчёт: [docs/VERIFICATION.md](docs/VERIFICATION.md). FastAPI на 8000 и Ollama
на 11434 в этой сессии не запущены (`connection refused`); живой inference
требует их запуска. Полный аудит WCAG и production TLS deployment не проводились.

## Добровольная поддержка проекта

Блок «Поддержать AI Navigation Assistant» расположен внизу главной страницы;
пункт «Поддержать проект» в меню ведёт к нему без отдельной страницы `/support`.
Все функции сайта остаются бесплатными.

Чтобы активировать кнопку, добавьте в **web/.env** переменную `DONATIONALERTS_URL`
со своей HTTPS-ссылкой вида `https://www.donationalerts.com/r/ВАШ_АККАУНТ`
(вместо заполнителя — настоящее имя из личной ссылки DonationAlerts), затем
перезапустите Django/Waitress. Принимаются только домены `donationalerts.com`
и `www.donationalerts.com`, путь `/r/имя`, без учётных данных, query и fragment.
Пустая или некорректная настройка оставляет кнопку неактивной. Чужого аккаунта
по умолчанию нет. Карточные данные и платежи обрабатываются только на внешней
странице DonationAlerts; сайт не получает их и не обращается к платёжным API.

### Перевод на Kaspi по номеру телефона

Самый простой способ без договора с платёжной системой: блок «Kaspi · перевод
по номеру» показывает номер и имя получателя и кнопку «Скопировать номер».
Жертвователь сам переводит любую сумму в приложении Kaspi.kz. Сайт этих
переводов не видит, ничего не записывает и не подтверждает — так и написано
в блоке. Включается двумя переменными в **web/.env**:

```
KASPI_TRANSFER_PHONE=+7 707 123 45 67
KASPI_TRANSFER_NAME=Имя Ф.
```

Принимаются только казахстанские номера (`+7`/`8`/`7` и 10 цифр, начиная с 7);
имя обязательно — Kaspi показывает его перед отправкой, и жертвователь сверяет.
Номер становится публичным. Регулярные переводы от незнакомых людей на личный
счёт стоит заранее обсудить с банком и уточнить налоговые вопросы.

### Демо-оплата картой (симуляция для показа)

`DONATION_DEMO_MODE=true` в **web/.env** добавляет сразу после DonationAlerts
карточку «Демо-режим · Оплата картой · симуляция» с кнопкой «Оплатить». Поток:
сумма → «Подтвердите оплату» (сумма, номер операции `DEMO-ГГГГММДД-XXXXXXXX`)
→ итог. На странице подтверждения три кнопки: «Оплатить N ₸», «Сымитировать
отказ банка» и «Отменить оплату». Итог показывает статус («Оплачен», «Не прошёл»
или «Отменён» с пометкой «демо»), сумму, номер операции и время.

Каждая страница крупно помечена «Демо-режим: деньги не списываются». Полей карты
нет, платёжная система не вызывается. Выбранный итог сохраняется как
`Donation` с провайдером «Демо-оплата (без денег)» и `is_test=True` — его видно
в `/admin/` среди пожертвований. Сумма и номер операции до подтверждения едут
в подписанной ссылке (`donations/demo.py`), которая действует час и не
подделывается; повторная отправка той же страницы не создаёт вторую запись.
Демо-записи не попадают на страницы статуса FreedomPay и в
`close_stale_donations`. Не больше 30 запусков в час с одного IP. По умолчанию
режим выключен: карточки нет, адреса `/support/donate/demo/…` отвечают 404.
Включайте его только на время показа.

### Второй способ: банковская карта через FreedomPay (KZT)

Блок FreedomPay показывается на сайте только при заданных ключах FreedomPay.

В том же блоке есть форма добровольной суммы для оплаты через
[FreedomPay Merchant API](https://freedompay.kz/docs-en/merchant-api/intro)
(приложение `donations`). Подписок и повторных списаний нет.

1. Форма отправляет сумму (по умолчанию 100–500 000 ₸) на
   `/support/donate/freedompay/start/`. Сайт создаёт запись `Donation`
   и подписанный запрос `init_payment.php`, затем перенаправляет на страницу
   оплаты FreedomPay. Данные карты сайт не получает.
2. FreedomPay вызывает Result URL `/support/donate/freedompay/result`
   (без завершающего `/`: подпись строится по последнему сегменту `result`).
   Принимаются только уведомления с верной MD5-подписью `pg_sig`, совпадающими
   заказом, суммой, валютой и режимом тестирования. `pg_result=1` → «Оплачен»,
   `0` → «Не прошёл». Ответ — подписанный XML `ok`/`rejected`/`error`;
   повторные уведомления обрабатываются идемпотентно.
3. Возврат браузера на `.../return/success|failure/` не считается оплатой:
   статус-страница уточняет его подписанным запросом `get_status3.php`
   (оплачен только при `pg_payment_status=success`). Возврат по `failure`
   без подтверждения помечает попытку «Отменён»; более позднее подписанное
   подтверждение оплаты имеет приоритет.

История попыток хранится в таблице `donations_donation` и видна администраторам
в Django Admin только для чтения. Пока не заданы `FREEDOMPAY_MERCHANT_ID`,
`FREEDOMPAY_SECRET_KEY` и HTTPS-адрес `DONATIONS_PUBLIC_BASE_URL`, форма
неактивна, а DonationAlerts работает как раньше. Переменные — в `.env.example`.

Брошенные попытки (человек закрыл страницу оплаты, уведомления нет) закрывает
`manage.py close_stale_donations` (`donations/cleanup.py`). Он берёт попытки
«Создан»/«Ожидает оплаты» старше `FREEDOMPAY_PAYMENT_LIFETIME` + 15 минут, по 50
за запуск, начиная со старых, и сначала спрашивает `get_status3.php`:
подписанный `success` → «Оплачен», любой другой ответ → «Отменён» с причиной
`expired`. Если FreedomPay не отвечает, попытка ждёт следующего запуска, но
не дольше суток. Попытки, не дошедшие до FreedomPay, и все попытки без ключей
закрываются без запроса. Оплата при этом не теряется: подписанное уведомление,
пришедшее позже, всё равно помечает пожертвование оплаченным.

Запуск каждые 15 минут через Планировщик заданий Windows — один раз на сервере,
под учётной записью сайта:

```powershell
powershell -ExecutionPolicy Bypass -File tools\register_donation_cleanup.ps1
```

Проверка: `Get-ScheduledTaskInfo -TaskName 'NaviSense donation cleanup'`
(`LastTaskResult` 0 — успешно); удаление:
`Unregister-ScheduledTask -TaskName 'NaviSense donation cleanup' -Confirm:$false`.
На Linux то же делает cron: `*/15 * * * * cd /path/web && .venv/bin/python manage.py close_stale_donations`.

Подключение: заключить договор с FreedomPay и получить в кабинете мерчанта
`merchant_id` и секретный ключ приёма платежей; новый магазин работает в
тестовом режиме, пока FreedomPay не переведёт его в рабочий после подписанного
акта подключения. Затем `manage.py migrate`, регистрация задачи
`tools\register_donation_cleanup.ps1`, проверка тестовыми картами из
документации и только после этого `FREEDOMPAY_TESTING_MODE=false`.
В документации явно не указаны имя скрипта для подписи ответов и полный список
`pg_payment_status`; это нужно сверить на тестовом платеже.

## Production / Windows WSGI

WhiteNoise раздаёт только собранную публичную статику, не `media/`
([документация](https://whitenoise.readthedocs.io/en/stable/django.html)).
Задайте реальные hosts/origins, секреты и `DJANGO_DEBUG=false`: автоматически
включатся secure cookies, HTTPS redirect и HSTS.

```powershell
$env:DJANGO_DEBUG = 'false'
.\.venv\Scripts\python.exe manage.py collectstatic --noinput
.\.venv\Scripts\python.exe manage.py check --deploy
```

За доверенным TLS reverse proxy, который подключается только к loopback Waitress:

```powershell
.\.venv\Scripts\waitress-serve.exe --listen=127.0.0.1:8001 --url-scheme=https config.wsgi:application
```

Proxy должен завершать HTTPS, сохранять Host и ограничивать body (например, 12 МиБ).
`--url-scheme=https` предназначен для такого proxy, а не обычного HTTP-доступа.
Приложение не доверяет произвольным forwarded-заголовкам.
Вернуться к локальной настройке из `.env`: `Remove-Item Env:\DJANGO_DEBUG`.
Резервируйте PostgreSQL, `.env` и приватные `media/` вместе; ограничьте ACL
секретов/файлов учётной записью, запускающей сайт.

## Документация и изменённые файлы

Все добавления только в `web/`. Полный перечень: [FILES.txt](FILES.txt).
Архитектура, ER, Use Case и примеры: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

```text
config/          Settings, URLs, WSGI/ASGI
accounts/        User, регистрация/login, профиль, роли, Admin, миграции
analyses/        Модели, валидация изображений, CRUD, private views, миграции
experiments/     Модели/through-связь, CRUD, Admin, миграции
core/            AuditLog, права, middleware, Landing, Admin dashboard
dashboard/       Личный кабинет и AI health
analytics/       PostgreSQL ORM aggregation, сравнение экспериментов
services/        AI Client и orchestration
templates/       Django Templates и HTMX fragments
static/          CSS, Vanilla JS, локальные Bootstrap/HTMX и лицензии
tests/           Автоматические тесты
tools/           PostgreSQL helper, HTTP smoke, Chromium capture, vendor downloads
docs/            Архитектура, диаграммы, отчёт, скриншоты
```

Расширенная аналитика ТЗ №19: [отчёт и запуск](docs/TZ19_REPORT.md),
[карта доступности метрик](docs/TZ19_METRIC_MAP.md),
[QA](docs/TZ19_QA.md), [производительность](docs/TZ19_PERFORMANCE.md).
Новые разделы доступны через панель разработчика и требуют прежнего
`reports.view_analytics`. Отсутствующие в мобильных JSON показатели явно
помечаются; новые зависимости и миграции не нужны.
