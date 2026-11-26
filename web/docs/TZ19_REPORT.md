# ТЗ №19 — NaviSense Web: Extended AI Analytics

Ветка `feat/tz19-extended-analytics`. Дата: 25 ноября 2026 года.
Расширен существующий Django-проект `web`. Стек, зависимости, модели БД,
мобильный формат, алгоритмы inference и система permissions сохранены.
Публикация и production deployment не выполнялись.

## Результат и фактическая доступность

Добавлены семь страниц компонентов, сравнение версий/сборок, экспорт CSV/JSON,
группированная навигация и сводка компонентов Overview. Используются Django
Templates, прежняя Design System, общие GET/HTMX-фильтры и локальный Chart.js
4.5.1. Статистики показываются только при наличии соответствующих источников.

**Страница компонента не означает наличия его телеметрии.** Depth и Smart Scene
сейчас не имеют источников в действующем мобильном экспорте. Для них реализованы
страницы, фильтры, разграничение доступа, экспорт состояния и явные объяснения
отсутствия данных. Численные метрики глубины/сцен, качество моделей, VLM cold/warm,
исходы VLM и очередь TTS остаются недоступными. Они не считаются выполненными
измерениями и не заполняются синтетическими событиями.

| Раздел | Реальная основа / поддержка | Ограничение |
| --- | --- | --- |
| Depth | Страница и состояния недоступности | Нет inference/distance/ground truth; MAE/RMSE не вычисляются |
| Safety | warnings, critical/cancelled/cooldown/stale; yolo_to_confirmation; PriorityCount schema 2 | Safety confirmation поддерживается веб-контрактом; классы/направления предупреждений и ошибки Safety отсутствуют |
| Smart Scene | Страница и будущие определения | Нет событий processed/single/group/crowd/merge/suppressed/priority changes |
| TTS | native start, confirmation→TTS, camera→TTS, command→TTS, cancelled/interrupted; типы ошибок сохранённого окна | Нет числа произнесённых сообщений, очереди/возраста доказательства/длительности речи |
| Wake word | activations/errors, inference/score; разрешённые типы ошибок | Score не accuracy; нет модели, listening time и акустической latency |
| ASR | recognized/unknown/no_command/voice errors, Vosk-named latency, RMS, окна ошибок и ручных команд | Имя метрики не подтверждает движок; нет полного количества attempts/executed commands, WER или всех команд по типам |
| VLM | Веб-импортёр уже принимает vlm_response_ms | В четырёх реальных мобильных экспортах метрика отсутствует; нет cold/warm/outcomes/quality |
| Versions | 2–5 разрешённых версий/сборок, базовая сборка, группировка условий, абсолютная/относительная разница | Для schema 1 и неизвестных условий значения видны без вывода об улучшении |
| Export | Все 12 аналитических разделов, CSV/JSON | Только разрешённая ограниченная выборка; исходные payload и владельцы исключены |

Полный реестр **103 определений** с исходными полями, типами/диапазонами,
единицами, поддержкой schema 1/2 и фактическим присутствием в каждом из четырёх
мобильных экспортов: [TZ19_METRIC_MAP.md](TZ19_METRIC_MAP.md).
Требования к будущим отчётам: [TZ19_FUTURE_REPORTS.md](TZ19_FUTURE_REPORTS.md).

## Архитектурный аудит

Изучены `analytics/queries.py` (аналитика серверных изображений, отдельный источник),
`analytics/telemetry.py`, `reports` (модели, импорт, queries, фильтры, privacy,
permissions), документация REPORT_FORMAT и результаты/тесты ТЗ №17/18.
Проверены четыре существующих файла `docs/tz11_*voice*.json` / bare-wake-code8
и источник экспорта `lib/services/beta_diagnostics.dart` (только чтение).

Переиспользованы `TestSession`, `TestReport`, `SessionMetric`, `ClassCount`,
`PriorityCount`, `visible_sessions`, `SessionFilterForm`, `filtered`, пагинация,
metric cards, chart cards/HTML alternatives, accessibility preferences и
`partial_request`. Новых приложений БД, таблиц, миграций, очередей, inference
серверов или пакетов обработки данных нет.

Слой `analytics/registry.py` хранит определения в Python. `engine.py` выполняет
выбранные SQL-агрегации нормализованных метрик. Из JSONB SQL получает только
min/max, разрешённые enum-гистограммы и код сборки; полные payload в Python
для аналитики не загружаются. Для окон ошибок/ручных попыток использована
штатная функция PostgreSQL `jsonb_path_query_array`, без сторонних расширений:
[официальная документация PostgreSQL 18](https://www.postgresql.org/docs/18/functions-json.html).

Фильтры сохраняются в URL. Ссылки между разделами и экспортом обновляются после
HTMX и Back/Forward. Нерелевантные page/sort/baseline не передаются в другие
разделы; одиночный app-фильтр снимается при переходе к выбору нескольких версий.
В варианте без JavaScript используются обычные серверные GET-формы и ссылки.

Изменения схематически:

```text
authorized visible_sessions → existing filtered/SessionFilterForm
  → selected SQL metric engine / explicit version cohorts
  → paginated HTML + accessible tables + lazy Chart.js
  → bounded permission-scoped CSV/JSON export
```

## Формулы и ограничения

- Mean = SUM(total) / SUM(n), причём n берётся только у строк с явной sum и n>0.
  Выборка только с p50/p95 не участвует в среднем; её n остаётся видимым.
- FPS = 1000 × SUM(frames) / SUM(active_detection_ms), только парные измерения
  с положительным активным временем. Полная длительность сессии не используется.
- Счётчики группируются по schema; фильтр типа теста общий и по умолчанию
  telemetry. Overview при смешанных схемах показывает отдельную таблицу, а не
  объединённые команды/предупреждения/ошибки. PriorityCount также разделён по schema.
- P50/P95/P99 выводятся и экспортируются по отдельным снимкам. Общий p95 из p95
  не вычисляется. Min/max — только явные источники, не оценки из процентилей.
- Operational share ASR = recognized / (recognized + unknown) × 100, только
  для одних и тех же снимков с обоими явными счётчиками. Пропущенные счётчики
  не становятся нулями. Это не accuracy, WER или доля всех попыток ASR.
- Ошибки сохраняются как counts доступного окна. Error rate отсутствует без
  соответствующего знаменателя. Нет Safety Score или рейтинга качества версий.
- Relative change = (candidate − baseline) / baseline × 100. При нулевой базе
  процент отсутствует; абсолютная разница может оставаться доступной.
- Versions разделяет устройство, Android, AI model version, режим, test_type и
  schema; различает version_code при одинаковом version_name. Разные/неизвестные
  условия, schema 1, отсутствующая пара или n<5 не дают утверждения об улучшении.
  Размеры выборок и предупреждения показаны в таблице. RAM имеет нейтральное
  направление; уменьшение latency и увеличение FPS трактуются по-разному.
- Неизвестное, измеренный 0, unsupported, n<5 и invalid — отдельные состояния.
  Даже большая выборка и одинаковые известные поля не доказывают причинность.

Одинаковые импорты дедуплицируются прежним механизмом. Изменённые schema 1
снимки могут перекрываться: без session ID и интервалов нельзя гарантировать
независимость и не считать одно событие дважды. Интерфейс и экспорт сообщают это.

## Маршруты

```text
/analytics/depth/       depth_analytics
/analytics/safety/      safety_analytics
/analytics/scene/       scene_analytics
/analytics/tts/         tts_analytics
/analytics/wake-word/   wake_word_analytics
/analytics/asr/         asr_analytics
/analytics/vlm/         vlm_analytics
/analytics/versions/    version_comparison
/analytics/export/      analytics_export
/analytics/data/?section=<component|versions>   existing telemetry_data
```

Прежние URLs и namespaces сохранены; отдельный REST API не создавался.

## Экспорт и безопасность

JSON содержит export_version, section, generated_at, source, filters,
metric_definitions, summary по схемам, rows, limitations. CSV имеет стабильные
англоязычные колонки с понятными label/unit/source/definition/n, правильным
экранированием, UTF-8 и защитой от formula injection (`= + - @`, ведущие
пробелы/табуляция/переводы строк). Числовые отрицательные дельты остаются числами.
Отсутствующие значения — null в JSON, пустые ячейки CSV; ноль сохраняется.

Download: `/analytics/export/?download=1&section=asr&format=json&schema=1`.
Версии выбираются со страницы сравнения; повторяющийся параметр versions и
baseline передаются в экспорт. Ошибки параметров отклоняются до агрегации.

Лимиты настроек: 1000 снимков, 5000 строк, 2 МиБ, до 200 групп устройств,
2–5 выбранных версий, ограничение групп условий и SQL statement timeout 5000 ms
в локальной транзакции экспорта. При превышении требуется сузить фильтры;
частичный файл не выдаётся. Ответы download имеют private/no-store.

HTML, JSON, графики и export требуют `reports.view_analytics`; объём данных
задаёт прежний `visible_sessions` и отдельное `view_all_reports`. Один доступ
к аналитике не открывает чужие отчёты. Списки доступных сборок строятся только
по разрешённым снимкам. Guest перенаправляется на вход; User/Tester без отдельного
permission получает 403. Tester сохраняет прежний доступ к своим разрешённым
отчётам и сессиям. Группы и их grants не изменены.

В экспорте нет owner/email/source_id, исходного JSON, кадров, звука, свободного
распознанного текста или пользовательских запросов. Технический session UUID
используется для связи строк процентилей со снимком. AuditLog и privacy middleware
не изменены; персональные данные не включаются в агрегаты.

Примеры созданы **только в тестовой БД из существующего реального schema 1 fixture**,
без наполнения рабочей БД и без синтетической телеметрии в примерах:
[tz19-asr.json](examples/tz19-asr.json), [tz19-asr.csv](examples/tz19-asr.csv).
generated_at и технические session UUID в этих примерах относятся к QA-импорту.

## Проверки, сохранность и производительность

Результаты финального прогона, измерения и открытые ручные проверки перечислены
в [TZ19_QA.md](TZ19_QA.md) и [TZ19_PERFORMANCE.md](TZ19_PERFORMANCE.md).
Скриншоты новых страниц: [desktop TTS](screenshots/tz19/after/desktop-tts.png),
[mobile TTS](screenshots/tz19/after/mobile-tts.png),
[versions](screenshots/tz19/after/desktop-versions.png),
[empty Depth](screenshots/tz19/after/desktop-depth.png),
[mobile navigation](screenshots/tz19/after/mobile-navigation.png).
Полный набор и машинные assertions: [checks.json](screenshots/tz19/after/checks.json).

Снимки строк/содержимого 28 таблиц до/после:
[TZ19_DATA_CHECK.json](TZ19_DATA_CHECK.json). Проверка исходных файлов относительно
начала задачи: [TZ19_FILE_CHECK.json](TZ19_FILE_CHECK.json).
Незакоммиченные изменения предыдущих задач были исходным состоянием и не
сбрасывались. Flutter/Kotlin/FastAPI и исходные тесты не редактировались.
Старые browser-сценарии повторно сформировали свои after-артефакты; их исходные
before-измерения и before-скриншоты сохранены.

Все новые/изменённые файлы, включая результаты QA: [TZ19_FILES.md](TZ19_FILES.md).
Удалений, новых зависимостей и миграций нет.

## Запуск и повторение проверок

```powershell
Set-Location D:\Dart\flutter\camera\web
.\.venv\Scripts\python.exe tools/init_postgres.py
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8001
```

Из другого терминала для полного набора, включая три существующих/новых
browser-сценария (нужны уже установленные Chrome/Edge и dev-зависимости проекта):

```powershell
$env:NAVISENSE_BROWSER_QA='1'
$env:NAVISENSE_TZ18_PHASE='after'
$env:NAVISENSE_TZ19_PHASE='after'
.\.venv\Scripts\python.exe manage.py test tests --noinput
Remove-Item Env:NAVISENSE_BROWSER_QA
Remove-Item Env:NAVISENSE_TZ18_PHASE
Remove-Item Env:NAVISENSE_TZ19_PHASE
```

Без флагов браузерные классы пропускаются. Режим `before` использовался один раз
до изменения старых страниц; повторно запускать его нельзя, чтобы не заменить
исходные измерения. Аудит сохранности — `tools/tz19_verify_data.py`;
`tools/tz19_verify_workspace.py` использует игнорируемый локальный снимок начала
этой сессии. Генератор карты источников — `tools/tz19_metric_map.py`.

Ручные NVDA/TalkBack, физический Android, реальный мобильный inference,
production load и полный WCAG 2.2 AA аудит остаются открытыми. Веб-проверки не
являются подтверждением качества или безопасности мобильных AI-моделей.
