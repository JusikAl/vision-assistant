# ТЗ №19 — проверки и открытые ограничения

## Автоматические тесты

Финальный полный прогон: **173 теста, OK**, включая все **129 исходных** тестов
ТЗ №18 и три browser-сценария. Новых тестов — 44; исходные тесты не изменены и
не ослаблены. Дедупликация, атомарность импорта, приватность, Community,
feedback, releases и пользовательские роли проверяются прежним набором.

| Новый набор | Число | Проверки |
| --- | ---: | --- |
| test_extended_engine.py | 11 | Реестр соответствует старому allowlist; все четыре реальных schema 1 импорта и дедупликация; взвешенное среднее, partial coverage, min/max, missing/zero/unsupported/insufficient/invalid; разделение схем; paired ratio; enum-окна; PriorityCount не ClassCount; отсутствие filler-графиков; SQL без передачи payload |
| test_extended_versions.py | 8 | version_code при одном имени; формула разницы; разные устройства/модели/режимы; неизвестные условия; n<5; нулевая база; percentile-only; schema 1; FPS; нейтральность counts; ограничение cohort/версий |
| test_extended_views.py | 10 | Все новые страницы/JSON; unsupported без canvas; HTMX и full document history restore; invalid dates/schema; compatible links; Guest/User/Tester denial; partial visibility без утечек сборок; пагинация без N+1; Overview по schema; отсутствие вызовов AI/network |
| test_extended_export.py | 14 | Все 12 разделов × CSV/JSON; active filters/schema/date; no payload/PII; own scope; неизвестные параметры; session/row/byte limits; CSV formula injection и quoting; per-session percentiles; sanitized distributions; выбранная baseline; null/NaN; friendly SQL timeout; sample counts устройств и caveats сравнения |
| test_tz19_browser.py | 1 | Изолированный повторяемый dataset, измерения, responsive, темы, labels, HTMX/history, Chart lifecycle, navigation focus, no-JS GET, chart fetch failure, скриншоты |

Перед изменениями отдельно прошли все исходные 129 тестов с browser-флагами.
Текущий полный набор запускается так, как указано в [TZ19_REPORT.md](TZ19_REPORT.md).
Локальный лог: `test-artifacts/tz19/final-tests.txt` (игнорируемый QA-артефакт).

## Браузер

Настоящий установленный Chromium/Chrome/Edge через существующий CDP helper,
сервер Django и отдельная test database. Никаких записей в рабочую БД.
Данные: существующий реальный schema 1 fixture и 24 явно синтетических schema 2
QA-отчёта для двух сборок QA-1. QA-данные на скриншотах не являются результатами
реального мобильного AI inference.

- Все девять новых страниц проверены при 320, 390, 768, 1440 и 1920 px:
  нет горизонтального overflow документа, повторяющихся ID и полей без labels.
  Широкие таблицы прокручиваются в существующем доступном контейнере.
- Скриншоты desktop 1440 / mobile 390 для каждой страницы.
- Количество Chart instances совпадает с canvas и HTML-таблицами; библиотека
  загружается ровно один раз при наличии графиков и не загружается без них.
- HTMX обновляет данные без полной навигации, сохраняет URL и фильтры,
  удаляет старые Chart instances. Back/Forward восстанавливает полный документ.
- Sidebar и верхний export-link сохраняют новые фильтры после HTMX, включая
  переход на пустую выборку; выбор baseline версии также работает через HTMX.
- Все страницы работают в dark + high contrast. Для TTS, versions и export
  проверены 200% текста и reduced motion без overflow документа; при скрытой
  боковой панели доступен отдельный раскрываемый список всех разделов.
- Offcanvas удерживает клавиатурный фокус, Escape закрывает меню и возвращает
  фокус на кнопку. Это проверка браузерного focus management, не аудит screen reader.
- При отключённом JS сервер отдаёт страницу с корректной пустой выборкой через GET.
- При преднамеренном отказе fetch данных графиков пользователь получает сообщение,
  а HTML-таблицы с измерениями остаются доступными.
- Прежний расширенный browser QA ТЗ №18 также повторно проходит: темы/контраст,
  формы, клавиатура, forced colors, responsive, JS lifecycle и общие пользовательские
  сценарии сохранены. Локальные vendor-библиотеки не изменялись; CSS дополнен
  только доступным переключением разделов при 200% текста.

Assertions и измерения: [checks.json](screenshots/tz19/after/checks.json).
Скриншоты: [desktop TTS](screenshots/tz19/after/desktop-tts.png),
[mobile TTS](screenshots/tz19/after/mobile-tts.png),
[dark versions](screenshots/tz19/after/dark-versions.png),
[empty TTS](screenshots/tz19/after/empty-tts.png),
[chart fetch error](screenshots/tz19/after/chart-error-tables-available.png).
Обновлённый Overview снят исходным regression-сценарием:
[overview](screenshots/tz18/after/overview.png).

## Системные проверки и сохранность

- `manage.py check` — без замечаний.
- `manage.py check --deploy` при `DJANGO_DEBUG=0` — без замечаний; это не deployment.
- `manage.py makemigrations --check --dry-run` — No changes detected.
- `manage.py collectstatic --noinput` — успешно, локальный manifest обновлён.
- `git diff --check -- web` — без ошибок whitespace (предупреждения LF/CRLF
  относятся к прежней настройке Git в Windows).
- 28 application tables: одинаковые counts и fingerprints before/after;
  [TZ19_DATA_CHECK.json](TZ19_DATA_CHECK.json). Импорт QA выполнялся в test DB.
- SHA-256 исходных файлов относительно начала задачи: вне web изменений нет,
  существующие тесты/миграции не редактировались, удалений нет;
  [TZ19_FILE_CHECK.json](TZ19_FILE_CHECK.json).
- Группы/permissions, импортёр, модели, миграции и privacy middleware сохранены.
  Секреты и приватные payload не публиковались.

## Открытые ручные проверки

Не выполнены и не объявляются выполненными: NVDA, TalkBack, физический Android,
сенсорный аудит реального устройства, реальные мобильные Depth/Safety/ASR/VLM
испытания, полноценный browser zoom и полный WCAG 2.2 AA аудит.
200% CSS-текста проверены отдельно и не подменяют настоящий zoom/assistive tech.

Нет production-нагрузочного теста; локальные timings не являются SLA.
Нет подтверждения точности AI-моделей, эффективности предотвращения столкновений
или причинного эффекта обновления. Недоступные мобильные источники перечислены
в [TZ19_FUTURE_REPORTS.md](TZ19_FUTURE_REPORTS.md).
