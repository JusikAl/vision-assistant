# ТЗ №17: NaviSense Web — отчёт реализации

Дата: 25 ноября 2026. Ветка: `feat/tz17-navisense-web`.
Объём этой реализации: веб-MVP P0. P1/P2 не объявляются выполненными.

## Аудит и переиспользование

Расширен существующий Django-проект `web`, без нового проекта и переноса
приложений в `apps/`. Сохранены PostgreSQL, кастомная accounts.User, email-вход,
Session Authentication, CSRF, Axes, формы, шаблоны, Bootstrap, HTMX, WhiteNoise,
Waitress, сервис HTTPX к отдельному FastAPI и действующие зависимости Python.

Переиспользованы core.AuditLog/audit, AuditedAdmin, private response middleware,
базовый layout, поля форм, профили, analyses и experiments. DonationAlerts,
добавленные до начала этой задачи, сохранены. Пользовательские изменения .env,
Flutter, Kotlin и FastAPI не редактировались. Часть файлов web уже имела изменения
до начала работы; они не сбрасывались и не коммитились автоматически.

До миграции: 2 пользователя, 3 загруженных изображения, 4 анализа, 2 детекции,
2 VLM-результата, 1 эксперимент, 1 связь эксперимента и 82 записи AuditLog.
Кластер: существующий локальный PostgreSQL 18 на 127.0.0.1:55432.
Реальная схема исследована через introspection и действующие Django models.

До применения миграций создан custom-format pg_dump в игнорируемой папке
`web/.postgres-local/backups/`. `tools/verify_migration.py` сравнил количество
и MD5 полного JSON-представления строк восьми существующих таблиц до/после:
**совпадают**. Результат: [tz17-migration-check.json](tz17-migration-check.json).
Группы и permissions закономерно расширены; данные пользователей не изменены.

## Что реализовано

- Роли User, Tester, Developer, Admin через Django Groups/Permissions;
  доступ к общей аналитике и ко всем отчётам разделён.
- Приватный импорт schema 1 из реального Flutter-экспорта: размер, UTF-8/JSON,
  версия, типы, диапазоны, allowlist приватности, атомарность, дедупликация.
- Дополнительный документированный адаптер schema 2, не требующий изменений
  мобильного приложения; позволяет хранить доступные счётчики кадров и времени.
- Overview, YOLO Analytics, Device Analytics, поиск и история тестовых снимков,
  фильтры периода/устройств/версий/режима/типа/схемы, сравнение до 10 выбранных
  моделей устройств, сортировка и пагинация.
- Chart.js 4.5.1 локально, восемь видов аналитических представлений; авторизованный
  JSON endpoint, текстовые таблицы, обработка отсутствующих данных и HTMX lifecycle.
- Публикации, категории, поиск/фильтры/сортировка/пагинация, редактирование
  и удаление своего поста, комментарии и ответы, реакции, жалобы, закрепление,
  скрытие модератором. Объявления требуют отдельного permission.
- Bug Reports: приватность по умолчанию, шаги/ожидаемый/фактический результат,
  устройство и версии, своя техническая сессия, назначение разработчика,
  статусы и неизменяемая история, комментарии автора и разработчика.
- Feature Requests: комментарии, статусы, официальный ответ, поиск,
  популярность, один голос пользователя на уровне UNIQUE в PostgreSQL.
- Базовые публичные профили: отображаемое имя, биография, дата регистрации,
  опциональная видимость публикаций; email автоматически не публикуется.
  В собственном профиле показаны последние публикации, комментарии, баги и отчёты.
- Релизы: версии/канал/даты/изменения/ограничения/HTTPS APK URL/SHA-256/Android,
  публикация, снятие с публикации, единственный текущий релиз на уровне БД.
  Без опубликованной версии сайт показывает отсутствие APK, а не фиктивную ссылку.
- Beta: инструкция, ограничения навигации, обратная связь, импорт, заявка с
  согласием. Администратор принимает заявку действием с выдачей Tester.
- Django Admin всех новых сущностей, поиск/фильтры, аудит изменений,
  отчёты и история статусов только для чтения. Социальные действия ограничены
  60 в час на пользователя через транзакционную блокировку и AuditLog.

## Итоговая структура и модели

```text
web/
  accounts/       User (существующий), UserProfile
  analyses/       UploadedImage, Analysis, Detection, VLMResult (сохранены)
  experiments/    Experiment, ExperimentAnalysis (сохранены)
  analytics/      queries.py (аналитика снимков), telemetry.py (тех. отчёты)
  dashboard/      существующий персональный обзор
  core/           AuditLog, middleware, permissions, social rate limit
  reports/        TestSession, TestReport, SessionMetric, ClassCount, PriorityCount
  community/      Post, Comment, Reaction, ContentReport
  feedback/       BugReport, BugStatusHistory, BugComment,
                  FeatureRequest, FeatureVote, FeatureComment
  releases/       AppRelease, BetaApplication
```

TestSession хранит нормализованные фильтруемые характеристики и nullable метрики.
TestReport связан с ним 1:1 и хранит очищенный JSONB и hash. SessionMetric — один
агрегат по имени метрики на сессию, с n/sum/p50/p95/p99. ClassCount/PriorityCount —
агрегаты по классу/приоритету, **не таблица каждой детекции**.

Все новые сущности с владельцем ссылаются на существующий accounts.User.
Отчёты, посты и обращения удаляются вместе с владельцем (CASCADE). Ссылка на
удалённую сессию в баге и удалённого ответственного — SET_NULL. Родитель удалённого
комментария — SET_NULL, ответы сохраняются. Содержимое отчётов не записывается в audit.

```mermaid
erDiagram
    User ||--o| UserProfile : profile
    User ||--o{ TestSession : owns
    TestSession ||--|| TestReport : sanitized_payload
    TestSession ||--o{ SessionMetric : summaries
    TestSession ||--o{ ClassCount : detections_by_class
    TestSession ||--o{ PriorityCount : warnings_by_priority
    User ||--o{ Post : authors
    Post ||--o{ Comment : comments
    Post ||--o{ Reaction : reactions
    Post ||--o{ ContentReport : reports
    User ||--o{ BugReport : authors
    TestSession o|--o{ BugReport : private_reference
    BugReport ||--o{ BugStatusHistory : history
    BugReport ||--o{ BugComment : discussion
    User ||--o{ FeatureRequest : proposes
    FeatureRequest ||--o{ FeatureVote : unique_user_vote
    FeatureRequest ||--o{ FeatureComment : discussion
    User ||--o| BetaApplication : applies
    User o|--o{ AuditLog : actions
```

AppRelease — самостоятельная таблица метаданных. APK не хранится в PostgreSQL.
На reaction, vote, content report и именованные агрегаты установлены UNIQUE;
на версии, текущий релиз, поддерживаемые схемы, диапазоны и порядок задержек —
UNIQUE/CHECK. Индексы покрывают владельца/дату, версии, категории и статусы.

## Миграции

1. accounts/0002_userprofile.py.
2. reports/0001_initial.py.
3. reports/0002_sessionmetric_session_metric_nonnegative_and_more.py.
4. community/0001_initial.py.
5. feedback/0001_initial.py.
6. releases/0001_initial.py.

Миграции добавляют таблицы и ограничения; существующие столбцы и строки
не удаляются и не переименовываются. Уже применены к локальной БД.
Роли синхронизируются post_migrate после создания permissions всех приложений.
Состав управляемых групп при migrate приводится к заданному коду набору;
для индивидуального ограничения используйте отдельные группы или прямые permissions.
Старые пользователи автоматически не повышаются до Tester/Developer/Admin.

## Маршруты и права

| Маршрут / named URL | Назначение / доступ |
| --- | --- |
| `/dashboard/`, dashboard | Существующий персональный обзор, login |
| `/analytics/`, analytics | Overview, reports.view_analytics |
| `/analytics/yolo/`, yolo_analytics | YOLO, reports.view_analytics |
| `/analytics/devices/`, device_analytics | Устройства, reports.view_analytics |
| `/analytics/data/`, telemetry_data | JSON графиков, те же серверные права и фильтры |
| `/analytics/images/`, image_analytics | Сохранённая персональная аналитика снимков |
| `/analytics/sessions/`, test_sessions | Сессии, login + проверка владельца/прав |
| `/analytics/sessions/<uuid>/`, test_session_detail | Детали сессии, те же проверки |
| `/reports/`, reports:index | История разрешённых отчётов |
| `/reports/import/`, reports:import | Импорт, reports.add_testreport + согласие |
| `/reports/<uuid>/`, reports:detail | Приватные детали отчёта |
| `/reports/<uuid>/download/`, reports:download | Очищенный JSON с проверкой владельца/прав |
| `/reports/<uuid>/delete/`, reports:delete | Подтверждение GET / удаление POST, только владелец |
| `/community/`, community:index | Публичная лента |
| `/community/create/`, community:create | Создание с community.add_post |
| `/community/posts/<id>/`, community:detail | Пост, скрытый — только автор/модератор |
| `/community/posts/<id>/edit/`, community:edit | Только автор |
| `/community/posts/<id>/delete/`, community:delete | Только автор, подтверждение + POST |
| `/community/posts/<id>/comments/`, community:comment | POST комментария/ответа |
| `/community/comments/<id>/delete/`, community:delete_comment | POST, автор/модератор |
| `/community/posts/<id>/react/`, community:react | POST, идемпотентные add/remove |
| `/community/posts/<id>/report/`, community:report | Жалоба, login + permission |
| `/community/posts/<id>/moderate/`, community:moderate | POST, moderate_post |
| `/community/members/<username>/`, community:member | Публичный профиль без email |
| `/bugs/`, feedback:bugs | Публичные + собственные; менеджеру разрешены приватные |
| `/bugs/create/`, feedback:bug_create | Создание обращения |
| `/bugs/<id>/`, feedback:bug_detail | Проверка видимости обращения |
| `/bugs/<id>/comments/`, feedback:bug_comment | POST автора/уполномоченного разработчика |
| `/bugs/<id>/manage/`, feedback:bug_manage | POST, manage_bugreport |
| `/features/`, feedback:features | Публичный список предложений |
| `/features/create/`, feedback:feature_create | Создание предложения |
| `/features/<id>/`, feedback:feature_detail | Предложение и обсуждение |
| `/features/<id>/comments/`, feedback:feature_comment | POST комментария |
| `/features/<id>/manage/`, feedback:feature_manage | POST, manage_featurerequest |
| `/features/<id>/vote/`, feedback:vote | POST, UNIQUE(feature,user) |
| `/releases/`, releases:index | Опубликованные релизы с наступившей датой |
| `/releases/<id>/`, releases:detail | Release Notes, SHA-256, APK URL |
| `/download/`, download | Текущий опубликованный релиз или отсутствие версии |
| `/beta/`, beta | Публичная инструкция и статус своей заявки |
| `/beta/apply/`, beta_apply | Заявка авторизованного пользователя с согласием |
| `/profile/`, profile | Существующий профиль с новыми собственными данными |
| `/admin/` | Существующий Django Admin, staff + Admin / superuser |

Гость читает публичную часть и релизы. User создаёт социальный контент,
обращения и заявку. Tester наследует эти возможности, импортирует отчёты
и видит свои снимки. Developer дополнительно получает view_analytics,
view_all_reports и управление обращениями. Admin получает модерацию,
релизы и ограниченное управление пользователями; произвольные auth permissions
и is_superuser доступны только superuser. Сама группа не выдаёт is_staff.

## Алгоритмы аналитики

Импорт нормализует разрешённые данные один раз. SQL ORM Count/Sum и GROUP BY
читают нормализованные поля и таблицы агрегатов, а не все JSONB payload.
История — 20 строк, лента — 15, комментарии — 20. Формы ответа на комментарий
проверяют один указанный ID вместо загрузки всех комментариев в select.

FPS = 1000 * SUM(frames) / SUM(active_detection_ms) только для строк с обеими
метриками и положительным временем; полная длительность сессии не используется.
Среднее = SUM(sum) / SUM(n) только по агрегатам с известной sum.
Показаны n всех сохранённых измерений и n, использованные для среднего.
Метрики разных схем разделены, telemetry/controlled выбираются отдельно.
Устройства группируются по модели/SDK/приложению/AI/схеме/режиму.

p50/p95/p99 отображаются на уровне сессии. Общие процентили из них не выводятся.
Число моделей устройств не равно числу физических устройств; число детекций
не равно числу уникальных объектов; число предупреждений не равно числу
предотвращённых столкновений. Precision/Recall/mAP, MAE/RMSE и точность речи
из неразмеченной телеметрии не вычисляются.

Графики ограничены 366 датами, 50 группами FPS/версий, 30 классами и 200 группами
устройств; для более длинной истории нужно сузить фильтры. Пропущенные значения
не заполняются случайными числами или нулями. Период фильтруется по дате теста,
отчёты без этой даты остаются только в итогах без фильтра периода.
Подробный контракт: [REPORT_FORMAT.md](REPORT_FORMAT.md).

## Проверки

- До разработки: 38 существующих тестов, все прошли.
- Итоговая suite с NAVISENSE_BROWSER_QA=1: **111 тестов, все прошли**.
  Без флага проходят 110 тестов, опциональный браузерный сценарий пропускается.
- Отдельная браузерная проверка: installed headless Chromium, изолированная
  PostgreSQL test database; Chart.js lifecycle, HTMX фильтры/комментарии/реакции/
  голоса, CSRF, multipart-дубликат, сохранение фокуса, 390px, labels — прошли.
- Проверены импорт четырёх реальных schema 1 экспортов и тестовая schema 2;
  повреждённый JSON/Unicode, типы, диапазоны, размер, единицы, обязательные поля,
  пропуски, уникальность, отказ сохранения, rollback и объектные permissions.
- Проверены собственные/чужие отчёты, закрытая аналитика, приватные баги,
  неподдельные роли/статусы/объявления, XSS-экранирование и CSRF/POST-only.
- `manage.py check`, `makemigrations --check --dry-run`, `collectstatic` — успешны.
- `check --deploy --fail-level WARNING` с DJANGO_DEBUG=false — без предупреждений.
  Локальный dev .env оставлен в DEBUG=True; предупреждения deploy-проверки при
  DEBUG=True ожидаемы. Production-сервер в этой задаче не развёртывался.
- `git diff --check` — без ошибок. requirements.txt/lock не обновлялись.
- Сохранность существующих строк проверена до/после реальных миграций.

Доступность: семантические заголовки/main, skip link, label для input/select/
textarea, scope/caption таблиц, видимый focus, live regions, текстовые альтернативы
графиков и отсутствие горизонтального переполнения на 390px проверены кодом
и браузером. Полный аудит WCAG 2.2 AA, NVDA и TalkBack **не проводился**:
перед публичным запуском нужна ручная проверка реальными экранными дикторами.
Проверка контрастности основных текстовых пар включена в браузерный сценарий;
она не заменяет аудит всех состояний.

Физические Offline/Connected, камера, микрофон и реальный inference повторно
не тестировались в этой задаче. Их исходники не менялись. Существующие Django
интеграционные тесты внешнего AI проходят с mock; это не проверка живой модели.
Community/Analytics не обращаются к FastAPI и работают при его отсутствии.

Скриншоты: [screenshots/tz17](screenshots/tz17/README.md). Они сделаны на тестовой
БД: показатели взяты из настоящего fixture, социальные записи — только тестовые.
В рабочую БД эти записи не добавлялись.

## Запуск и применение

```powershell
Set-Location D:\Dart\flutter\camera\web
.\.venv\Scripts\python.exe tools\init_postgres.py
.\.venv\Scripts\python.exe tools\backup_database.py
.\.venv\Scripts\python.exe manage.py migrate --plan
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py collectstatic --noinput
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8001
```

Для отдельной проверки сохранности существующей установленной БД после бэкапа
можно заменить migrate на `python tools/verify_migration.py`. Helper рассчитан
на восемь существующих таблиц этого проекта, а не на пустую БД.
Для иной версии PostgreSQL у backup helper есть `--bin`.
Бэкап вне Git; восстановление выполняется оператором через pg_restore
после остановки записи в БД и проверки выбранной целевой базы.
Не запускайте restore поверх рабочей БД без отдельного плана восстановления.

Создайте superuser стандартной командой createsuperuser, затем в `/admin/`
выдайте нужные группы пользователям. Для тестировщиков также доступно действие
принятия BetaApplication. Публичный релиз нужно заполнить реальными данными и
действительным URL/SHA-256; автоматической публикации локального APK нет.

```powershell
.\.venv\Scripts\python.exe manage.py test tests --noinput
$env:NAVISENSE_BROWSER_QA='1'
.\.venv\Scripts\python.exe manage.py test tests.test_tz17_browser --noinput
Remove-Item Env:NAVISENSE_BROWSER_QA
```

Для браузерного сценария нужны уже установленный Chrome/Edge и существующие
dev dependencies из requirements-dev.txt. Новых Python-зависимостей нет.
Новая frontend-зависимость — [Chart.js 4.5.1](https://github.com/chartjs/Chart.js/releases/tag/v4.5.1),
MIT, локальный UMD, LICENSE и SHA256SUMS. Жизненный цикл графиков следует
[Chart.js API](https://www.chartjs.org/docs/latest/developers/api.html).

## Ограничения и Roadmap

| Этап | Статус |
| --- | --- |
| 1 Audit P0 | Выполнен, ветка/схема/авторизация/отчёты/бэкап/план проверены |
| 2 Authentication P0 | Выполнен; базовый профиль, группы, серверные permissions |
| 3 Import P0 | Выполнен; реальные schema 1 + опциональный адаптер schema 2 |
| 4 Analytics MVP P0 | Реализован и протестирован; поля вне текущего экспорта неизвестны |
| 5 Social MVP P0 | Реализован и протестирован |
| 6 Administration/Beta P0 | Реализован и протестирован; реальный релиз наполняется оператором |
| 7 Extended analytics P1 | Не начат: отдельные Depth/Safety/TTS/Voice/VLM страницы, CSV/JSON экспорт аналитики |
| 8 Research P1 | Не начат: registry/datasets/model comparison; существующие experiments сохранены |
| 9 Community P2 | Не начат: уведомления, волонтёры, аватары, расширенные профили/модерация; DonationAlerts сохранён |
| 10 Mobile telemetry P2 | Не начат; только ручной экспорт/импорт, мобильный код не менялся |
| 11 Testing P0 | Автоматические/браузерные/миграционные проверки выполнены; ручной NVDA/TalkBack и живой мобильный regression остаются |

Дополнительно: истинные session IDs/даты/FPS/confidence histogram/input resolution
не могут появиться из старых schema 1 отчётов; они не подменяются выдуманными
значениями. Поддержка input resolution/confidence histogram как новых полей
импорта пока не добавлена. Расширение экспорта — отдельная согласованная задача,
не блокирующая автономную мобильную навигацию. Объём не объявляется полностью
проверенным на реальных устройствах до выполнения ручных проверок.

Точный список новых/изменённых файлов и исходных пользовательских изменений:
[TZ17_FILES.txt](TZ17_FILES.txt). Удалённых файлов нет.
